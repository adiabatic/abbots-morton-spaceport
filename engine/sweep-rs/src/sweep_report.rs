//! The deep sweep's progress report, which the sweep driver prints while its units run ([`crate::sweep_run`]): `engine/tools/deep_sweep.py`'s `SweepProgress`, whose docstring argues the estimate, and its helpers `smoothed_rate`, `schedule_finish` and `unit_kind`, with `console.fmt_count`, `console.fmt_duration` and `peak_rss.format_gb`, which the lines are written in. Every time is in seconds on the driver's monotonic clock, and the arithmetic is Python's float arithmetic, done in the same order, so a fixed sequence of samples gives the lines the Python gives, which the tests of this module hold as literal lines.
//!
//! The parent's record of each unit's walk ([`Progress`]) is indexed by the unit's slot in the driver's order, and the report built from it sums each configuration's units: the total is a `[progress] <k>/<n> texts` counter line in `console`'s protocol, with the elapsed time, the rate since the last report, the estimated finish, the running units' footprint and the swap in use riding on it, and one `deep sweep[<config>]: ` line follows for each configuration in the order its first unit comes.
//!
//! The estimate is a schedule, not the total rate extrapolated. A running unit has its remaining texts left at its own rate, taken over the last [`RATE_WINDOW_SHARE`] of its texts ([`smoothed_rate`]), once it has shaped that many. A queued unit takes its whole count at the rate of its kind ([`Kind`]): the texts of the units of that kind over their durations, a finished one's as it ran and a running one's elapsed time plus its remaining texts at its own rate. A kind's rate counts only the units that are finished or have a rate over the whole window, and only when there are none the rates the running ones have made so far. [`schedule_finish`] then places the queued units, in the order the pool takes them, into the slots as they free.

use std::cmp::Reverse;
use std::collections::{BinaryHeap, VecDeque};

/// The share of a unit's texts the rate its estimate uses spans, `deep_sweep.RATE_WINDOW_SHARE`.
pub const RATE_WINDOW_SHARE: f64 = 0.1;

/// The kind a unit is priced with, `deep_sweep.unit_kind`: the overlay, a cosmetic configuration, and every other unit, a targeted one among them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Overlay,
    Cosmetic,
    Settlement,
}

/// One unit as the report counts it: its configuration, its count of texts to shape and its kind.
#[derive(Clone, Debug)]
pub struct Unit {
    pub config: String,
    pub texts: u64,
    pub kind: Kind,
}

#[derive(Clone, Debug)]
struct Walk {
    texts: u64,
    kind: Kind,
    samples: VecDeque<(f64, u64)>,
    first: Option<(f64, u64)>,
    finished: Option<f64>,
}

impl Walk {
    fn done(&self) -> u64 {
        self.samples.back().map_or(0, |sample| sample.1)
    }

    fn running(&self) -> bool {
        self.first.is_some() && self.finished.is_none()
    }

    fn window(&self) -> f64 {
        RATE_WINDOW_SHARE * self.texts as f64
    }
}

/// `console.fmt_count`: thousands separated by commas.
pub fn fmt_count(value: u64) -> String {
    let digits = value.to_string();
    let mut out = String::with_capacity(digits.len() + digits.len() / 3);
    for (at, digit) in digits.chars().enumerate() {
        if at > 0 && (digits.len() - at).is_multiple_of(3) {
            out.push(',');
        }
        out.push(digit);
    }
    out
}

/// `console.fmt_duration`: tenths of a second under 59.95 seconds, minutes and seconds under an hour, and hours and minutes above, the whole seconds rounded half to even as Python's `round` rounds.
pub fn fmt_duration(seconds: f64) -> String {
    let value = seconds.max(0.0);
    if value < 59.95 {
        return format!("{value:.1}s");
    }
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let total = value.round_ties_even() as u64;
    if total < 3600 {
        format!("{}m{:02}s", total / 60, total % 60)
    } else {
        format!("{}h{:02}m", total / 3600, (total % 3600) / 60)
    }
}

/// `peak_rss.format_gb`: decimal gigabytes to two places.
pub fn format_gb(bytes: u64) -> String {
    format!("{:.2}", bytes as f64 / 1e9)
}

/// `deep_sweep.smoothed_rate`: the texts a second between the newest sample and the newest one at least `window` texts before it, or the oldest when none is that far back, or none when they span no time or no texts.
pub fn smoothed_rate(samples: &VecDeque<(f64, u64)>, window: f64) -> Option<f64> {
    if samples.len() < 2 {
        return None;
    }
    let (end_time, end_done) = *samples.back()?;
    let (mut start_time, mut start_done) = *samples.front()?;
    for (moment, done) in samples {
        if *done as f64 > end_done as f64 - window {
            break;
        }
        (start_time, start_done) = (*moment, *done);
    }
    if end_time <= start_time || end_done <= start_done {
        return None;
    }
    Some((end_done - start_done) as f64 / (end_time - start_time))
}

/// A float the heap orders by `f64::total_cmp`.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Seconds(f64);

impl Eq for Seconds {}

impl PartialOrd for Seconds {
    fn partial_cmp(&self, other: &Self) -> Option<std::cmp::Ordering> {
        Some(self.cmp(other))
    }
}

impl Ord for Seconds {
    fn cmp(&self, other: &Self) -> std::cmp::Ordering {
        self.0.total_cmp(&other.0)
    }
}

/// `deep_sweep.schedule_finish`: the seconds from now at which each unit finishes, given the seconds each running one has left, each queued one's whole duration in the order the pool takes them, and the pool's slots. Each queued unit starts in the slot that frees first.
pub fn schedule_finish(
    running: &[(usize, f64)],
    queued: &[(usize, f64)],
    slots: usize,
) -> Vec<(usize, f64)> {
    let mut finishes: Vec<(usize, f64)> = running.to_vec();
    let mut free: BinaryHeap<Reverse<Seconds>> = running
        .iter()
        .map(|(_, left)| Reverse(Seconds(*left)))
        .collect();
    for _ in running.len()..slots {
        free.push(Reverse(Seconds(0.0)));
    }
    for (slot, seconds) in queued {
        let Reverse(Seconds(start)) = free.pop().unwrap_or(Reverse(Seconds(0.0)));
        let finish = start + seconds;
        finishes.push((*slot, finish));
        free.push(Reverse(Seconds(finish)));
    }
    finishes
}

fn per_second(start: (f64, u64), end: (f64, u64)) -> Option<f64> {
    (end.0 > start.0).then(|| (end.1 as f64 - start.1 as f64) / (end.0 - start.0))
}

/// Python's `round` of a rate: half to even, and a rate is never negative.
fn rounded(rate: f64) -> u64 {
    #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
    let whole = rate.round_ties_even().max(0.0) as u64;
    whole
}

fn fmt_rate(rate: Option<f64>) -> String {
    rate.map_or_else(
        || "no rate yet".to_owned(),
        |rate| format!("{} texts/s", fmt_count(rounded(rate))),
    )
}

/// The record and the report, `deep_sweep.SweepProgress`, as the module docstring describes. `clock` writes a time of day for the finish, `%a %H:%M` of epoch seconds ([`crate::sweep_proc::day_and_time`] on the local clock).
pub struct Progress {
    walks: Vec<Walk>,
    configs: Vec<(String, Vec<usize>)>,
    slots: usize,
    started: f64,
    marked: Option<(f64, u64)>,
    config_marked: Vec<Option<(f64, u64)>>,
    clock: fn(f64) -> String,
}

impl Progress {
    pub fn new(units: &[Unit], slots: usize, started: f64, clock: fn(f64) -> String) -> Self {
        let mut configs: Vec<(String, Vec<usize>)> = Vec::new();
        let mut walks = Vec::with_capacity(units.len());
        for (slot, unit) in units.iter().enumerate() {
            let config = match configs.iter().position(|(name, _)| *name == unit.config) {
                Some(at) => at,
                None => {
                    configs.push((unit.config.clone(), Vec::new()));
                    configs.len() - 1
                }
            };
            configs[config].1.push(slot);
            walks.push(Walk {
                texts: unit.texts,
                kind: unit.kind,
                samples: VecDeque::new(),
                first: None,
                finished: None,
            });
        }
        let config_marked = vec![None; configs.len()];
        Self {
            walks,
            configs,
            slots,
            started,
            marked: None,
            config_marked,
            clock,
        }
    }

    pub fn started(&self) -> f64 {
        self.started
    }

    /// Records that the unit in `slot` is running and has shaped `done` texts as read at `now`, and that it started at `began` when that is known; a count is kept only when it changes.
    pub fn observe(&mut self, slot: usize, done: u64, now: f64, began: Option<f64>) {
        let walk = &mut self.walks[slot];
        if walk.finished.is_some() {
            return;
        }
        if walk.first.is_none() {
            let first = began.map_or((now, done), |began| (began.min(now), 0));
            walk.first = Some(first);
            walk.samples.push_back(first);
        }
        if done == walk.done() {
            return;
        }
        walk.samples.push_back((now, done));
        let window = walk.window();
        while walk.samples.len() > 2 && walk.samples[1].1 as f64 <= done as f64 - window {
            walk.samples.pop_front();
        }
    }

    /// Records that the unit in `slot` returned at `now` having shaped `done` texts, and started at `began` when that is known and no reading saw it running.
    pub fn finish(&mut self, slot: usize, now: f64, done: u64, began: Option<f64>) {
        let walk = &mut self.walks[slot];
        if walk.first.is_none() {
            walk.first = Some((began.map_or(now, |began| began.min(now)), 0));
        }
        walk.samples.push_back((now, done));
        walk.finished = Some(now);
    }

    pub fn running(&self, slot: usize) -> bool {
        self.walks[slot].running()
    }

    fn rate(walk: &Walk, whole_window: bool) -> Option<f64> {
        let window = walk.window();
        if whole_window
            && !walk
                .samples
                .front()
                .is_some_and(|first| first.1 as f64 <= walk.done() as f64 - window)
        {
            return None;
        }
        smoothed_rate(&walk.samples, window)
    }

    /// `SweepProgress.kind_rate`: the texts a second of the started units of `kind`.
    pub fn kind_rate(&self, kind: Kind, now: f64) -> Option<f64> {
        for whole_window in [true, false] {
            let mut texts = 0.0;
            let mut seconds = 0.0;
            for walk in &self.walks {
                let Some(first) = walk.first.filter(|_| walk.kind == kind) else {
                    continue;
                };
                let duration = match walk.finished {
                    Some(finished) => finished - first.0,
                    None => {
                        let Some(rate) = Self::rate(walk, whole_window) else {
                            continue;
                        };
                        now - first.0 + (walk.texts as f64 - walk.done() as f64) / rate
                    }
                };
                if duration > 0.0 {
                    texts += walk.texts as f64;
                    seconds += duration;
                }
            }
            if seconds > 0.0 {
                return Some(texts / seconds);
            }
        }
        None
    }

    /// `SweepProgress.estimate`: the seconds from `now` at which each unfinished unit finishes, by slot, none for a unit without an estimate and for every queued one when any lacks one, and at which the whole sweep does.
    pub fn estimate(&self, now: f64) -> (Vec<(usize, Option<f64>)>, Option<f64>) {
        let mut running: Vec<(usize, Option<f64>)> = Vec::new();
        let mut queued: Vec<(usize, Option<f64>)> = Vec::new();
        for (slot, walk) in self.walks.iter().enumerate() {
            if walk.finished.is_some() {
                continue;
            }
            if walk.first.is_none() {
                let rate = self.kind_rate(walk.kind, now);
                queued.push((slot, rate.map(|rate| walk.texts as f64 / rate)));
                continue;
            }
            let rate = match Self::rate(walk, true) {
                Some(rate) if rate != 0.0 => Some(rate),
                _ => self.kind_rate(walk.kind, now),
            };
            running.push((
                slot,
                rate.map(|rate| (walk.texts as f64 - walk.done() as f64) / rate),
            ));
        }
        let known_running: Vec<(usize, f64)> = running
            .iter()
            .filter_map(|(slot, left)| left.map(|left| (*slot, left)))
            .collect();
        let known_queued: Vec<(usize, f64)> = queued
            .iter()
            .filter_map(|(slot, seconds)| seconds.map(|seconds| (*slot, seconds)))
            .collect();
        if known_running.len() < running.len() || known_queued.len() < queued.len() {
            let mut finishes = running;
            finishes.extend(queued.iter().map(|(slot, _)| (*slot, None)));
            return (finishes, None);
        }
        let finishes = schedule_finish(&known_running, &known_queued, self.slots);
        let total = finishes
            .iter()
            .map(|(_, seconds)| *seconds)
            .fold(None, |most: Option<f64>, seconds| {
                Some(most.map_or(seconds, |most| if seconds > most { seconds } else { most }))
            })
            .unwrap_or(0.0);
        (
            finishes
                .into_iter()
                .map(|(slot, seconds)| (slot, Some(seconds)))
                .collect(),
            Some(total),
        )
    }

    /// `SweepProgress.config_finish`: when the configuration's last unfinished unit finishes, or none when any of them has no estimate.
    fn config_finish(&self, config: usize, finishes: &[(usize, Option<f64>)]) -> Option<f64> {
        let mut most: Option<f64> = None;
        for slot in &self.configs[config].1 {
            if self.walks[*slot].finished.is_some() {
                continue;
            }
            let seconds = finishes
                .iter()
                .find(|(at, _)| at == slot)
                .and_then(|(_, seconds)| *seconds)?;
            most = Some(most.map_or(seconds, |most| if seconds > most { seconds } else { most }));
        }
        Some(most.unwrap_or(0.0))
    }

    fn fmt_finish(&self, seconds: Option<f64>, wall: f64) -> String {
        seconds.map_or_else(
            || "finish not yet estimated".to_owned(),
            |seconds| {
                format!(
                    "finishing in {}, at {}",
                    fmt_duration(seconds),
                    (self.clock)(wall + seconds)
                )
            },
        )
    }

    /// `SweepProgress.report`: one report as of `now`, with `wall` the epoch seconds at `now`; `footprints` maps each running unit's slot to its footprint, none where it could not be read, and `swap` is the machine's swap in use.
    pub fn report(
        &mut self,
        now: f64,
        wall: f64,
        footprints: &[(usize, Option<u64>)],
        swap: Option<u64>,
    ) -> Vec<String> {
        let (finishes, total_finish) = self.estimate(now);
        let done: u64 = self.walks.iter().map(Walk::done).sum();
        let texts: u64 = self.walks.iter().map(|walk| walk.texts).sum();
        let since = if self.marked.is_none() {
            "since the start"
        } else {
            "since the last report"
        };
        let readable: Vec<u64> = footprints
            .iter()
            .filter_map(|(_, footprint)| *footprint)
            .collect();
        let workers = if readable.is_empty() {
            "no worker footprint readable".to_owned()
        } else {
            format!(
                "{} {} {} GB",
                readable.len(),
                if readable.len() == 1 {
                    "worker holds"
                } else {
                    "workers hold"
                },
                format_gb(readable.iter().sum())
            )
        };
        let held = swap.map_or_else(
            || "swap unreadable".to_owned(),
            |swap| format!("{} GB of swap in use", format_gb(swap)),
        );
        let mut lines = vec![format!(
            "[progress] {done}/{texts} texts, {} elapsed, {} {since}, {}, {workers}, {held}",
            fmt_duration(now - self.started),
            fmt_rate(per_second(
                self.marked.unwrap_or((self.started, 0)),
                (now, done)
            )),
            self.fmt_finish(total_finish, wall),
        )];
        for config in 0..self.configs.len() {
            let (name, slots) = &self.configs[config];
            let walks: Vec<&Walk> = slots.iter().map(|slot| &self.walks[*slot]).collect();
            let config_done: u64 = walks.iter().map(|walk| walk.done()).sum();
            let config_texts: u64 = walks.iter().map(|walk| walk.texts).sum();
            let counts = format!(
                "deep sweep[{name}]: {}/{} texts",
                fmt_count(config_done),
                fmt_count(config_texts)
            );
            let starts: Vec<f64> = walks
                .iter()
                .filter_map(|walk| walk.first.map(|first| first.0))
                .collect();
            let Some(earliest) = starts.iter().copied().reduce(f64::min) else {
                lines.push(format!(
                    "{counts}, queued, {}",
                    self.fmt_finish(self.config_finish(config, &finishes), wall)
                ));
                continue;
            };
            let ends: Vec<f64> = walks.iter().filter_map(|walk| walk.finished).collect();
            if ends.len() == walks.len() {
                let latest = ends.iter().copied().reduce(f64::max).unwrap_or(earliest);
                lines.push(format!(
                    "{counts}, finished in {}",
                    fmt_duration(latest - earliest)
                ));
                continue;
            }
            let live: Vec<usize> = slots
                .iter()
                .copied()
                .filter(|slot| self.walks[*slot].running())
                .collect();
            let units = if slots.len() > 1 {
                format!(
                    ", {} of {} units running{}",
                    live.len(),
                    slots.len(),
                    if ends.is_empty() {
                        String::new()
                    } else {
                        format!(", {} finished", ends.len())
                    }
                )
            } else {
                String::new()
            };
            let marked = self.config_marked[config];
            let own_since = if marked.is_some() {
                "since the last report"
            } else {
                "since it started"
            };
            let rate = per_second(marked.unwrap_or((earliest, 0)), (now, config_done));
            let held_by: Vec<u64> = live
                .iter()
                .filter_map(|slot| {
                    footprints
                        .iter()
                        .find(|(at, _)| at == slot)
                        .and_then(|(_, footprint)| *footprint)
                })
                .collect();
            let holds = if live.is_empty() {
                "no unit running".to_owned()
            } else if held_by.is_empty() {
                "footprint unreadable".to_owned()
            } else {
                format!("holding {} GB", format_gb(held_by.iter().sum()))
            };
            lines.push(format!(
                "{counts}{units}, running for {}, {} {own_since}, {}, {holds}",
                fmt_duration(now - earliest),
                fmt_rate(rate),
                self.fmt_finish(self.config_finish(config, &finishes), wall)
            ));
            self.config_marked[config] = Some((now, config_done));
        }
        self.marked = Some((now, done));
        lines
    }
}

/// The report's schedule as the driver runs it, `deep_sweep._Reports`: a report at each `every` seconds from the start that a reading reaches while a unit runs or waits.
pub struct Reports {
    pub progress: Progress,
    every: f64,
    next: f64,
}

impl Reports {
    pub fn new(progress: Progress, every: f64) -> Self {
        let next = progress.started() + every;
        Self {
            progress,
            every,
            next,
        }
    }

    /// The seconds until the next report is due.
    pub fn due(&self, now: f64) -> f64 {
        self.next - now
    }

    /// Whether a reading at `now` makes a report, moving the next one past `now` when it does.
    pub fn take_due(&mut self, now: f64) -> bool {
        if now < self.next {
            return false;
        }
        while self.next <= now {
            self.next += self.every;
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn utc(epoch: f64) -> String {
        const DAYS: [&str; 7] = ["Thu", "Fri", "Sat", "Sun", "Mon", "Tue", "Wed"];
        #[allow(clippy::cast_possible_truncation, clippy::cast_sign_loss)]
        let seconds = epoch.floor() as u64;
        let day = DAYS[usize::try_from((seconds / 86_400) % 7).expect("a weekday")];
        format!(
            "{day} {:02}:{:02}",
            (seconds % 86_400) / 3600,
            (seconds % 3600) / 60
        )
    }

    fn unit(config: &str, texts: u64, kind: Kind) -> Unit {
        Unit {
            config: config.to_owned(),
            texts,
            kind,
        }
    }

    /// `test_deep_sweep._many_unit_sweep`: two slots over the overlay's 1,000 texts and two settlement configurations of two 10,000-text units each, read up to 115 seconds in.
    fn many_unit_sweep() -> Progress {
        let units = [
            unit("ss10", 1_000, Kind::Overlay),
            unit("default", 10_000, Kind::Settlement),
            unit("default", 10_000, Kind::Settlement),
            unit("ss03", 10_000, Kind::Settlement),
            unit("ss03", 10_000, Kind::Settlement),
        ];
        let mut progress = Progress::new(&units, 2, 0.0, utc);
        progress.observe(1, 0, 5.0, None);
        progress.finish(0, 50.0, 1_000, Some(5.0));
        progress.observe(2, 0, 55.0, None);
        for (moment, first, second) in [
            (55.0, 5_000, 0),
            (105.0, 8_000, 2_000),
            (115.0, 9_000, 3_000),
        ] {
            progress.observe(1, first, moment, None);
            progress.observe(2, second, moment, None);
        }
        progress
    }

    fn close(found: &[(usize, Option<f64>)], expected: &[(usize, f64)]) {
        let mut found: Vec<(usize, f64)> = found
            .iter()
            .map(|(slot, seconds)| (*slot, seconds.expect("estimated")))
            .collect();
        found.sort_by_key(|(slot, _)| *slot);
        assert_eq!(found.len(), expected.len(), "{found:?}");
        for ((slot, seconds), (want_slot, want)) in found.iter().zip(expected) {
            assert_eq!(slot, want_slot);
            assert!((seconds - want).abs() < 1e-9, "{slot}: {seconds} != {want}");
        }
    }

    /// `test_the_estimate_places_each_queued_unit_in_the_slot_that_frees_first`.
    #[test]
    fn the_estimate_places_each_queued_unit_in_the_slot_that_frees_first() {
        let mut finishes = schedule_finish(&[(1, 100.0), (2, 300.0)], &[(3, 200.0), (4, 50.0)], 2);
        finishes.sort_by_key(|(slot, _)| *slot);
        assert_eq!(finishes, [(1, 100.0), (2, 300.0), (3, 300.0), (4, 350.0)]);
        assert_eq!(
            schedule_finish(&[(1, 100.0)], &[(3, 200.0)], 2),
            [(1, 100.0), (3, 200.0)]
        );
    }

    /// `test_the_estimate_runs_each_unit_at_its_own_rate_and_schedules_the_queue_at_its_kinds`.
    #[test]
    fn the_estimate_runs_each_unit_at_its_own_rate_and_schedules_the_queue_at_its_kinds() {
        let mut progress = many_unit_sweep();
        let (finishes, total) = progress.estimate(115.0);
        close(&finishes, &[(1, 10.0), (2, 70.0), (3, 135.0), (4, 195.0)]);
        assert!((total.expect("estimated") - 195.0).abs() < 1e-9);
        progress.observe(2, 4_000, 125.0, None);
        progress.finish(1, 125.0, 10_000, None);
        progress.observe(3, 300, 130.0, Some(125.0));
        progress.observe(2, 4_500, 130.0, None);
        let (finishes, total) = progress.estimate(130.0);
        close(&finishes, &[(2, 55.0), (3, 9_700.0 / 80.0), (4, 180.0)]);
        assert!((total.expect("estimated") - 180.0).abs() < 1e-9);
        let mut fresh = Progress::new(
            &[
                unit("default", 100_000, Kind::Settlement),
                unit("default", 100_000, Kind::Settlement),
            ],
            1,
            0.0,
            utc,
        );
        fresh.observe(0, 0, 5.0, None);
        assert_eq!(fresh.estimate(10.0), (vec![(0, None), (1, None)], None));
    }

    /// `test_a_cosmetic_configuration_prices_only_units_of_its_own_kind`.
    #[test]
    fn a_cosmetic_configuration_prices_only_units_of_its_own_kind() {
        let units = [
            unit("ss06", 1_000, Kind::Cosmetic),
            unit("default", 10_000, Kind::Settlement),
            unit("default", 10_000, Kind::Settlement),
            unit("default", 10_000, Kind::Settlement),
        ];
        let mut progress = Progress::new(&units, 2, 0.0, utc);
        progress.finish(0, 1.0, 1_000, Some(0.0));
        progress.observe(1, 500, 5.0, Some(0.0));
        progress.observe(2, 400, 5.0, Some(1.0));
        assert!((progress.kind_rate(Kind::Cosmetic, 5.0).expect("a rate") - 1_000.0).abs() < 1e-9);
        assert!((progress.kind_rate(Kind::Settlement, 5.0).expect("a rate") - 100.0).abs() < 1e-9);
        let (finishes, total) = progress.estimate(5.0);
        close(&finishes, &[(1, 95.0), (2, 96.0), (3, 195.0)]);
        assert!((total.expect("estimated") - 195.0).abs() < 1e-9);
    }

    /// `test_a_report_is_a_counter_line_with_one_line_per_configuration_after_it`, its times of day in UTC.
    #[test]
    fn a_report_is_a_counter_line_with_one_line_per_configuration_after_it() {
        let mut progress = many_unit_sweep();
        let wall = 1_790_000_000.0;
        let at = |seconds: f64| utc(wall + seconds);
        let lines = progress.report(
            115.0,
            wall,
            &[(1, Some(2_000_000_000)), (2, Some(1_500_000_000))],
            Some(1_250_000_000),
        );
        assert_eq!(
            lines,
            [
                format!(
                    "[progress] 13000/41000 texts, 1m55s elapsed, 113 texts/s since the start, finishing in 3m15s, at {}, 2 workers hold 3.50 GB, 1.25 GB of swap in use",
                    at(195.0)
                ),
                "deep sweep[ss10]: 1,000/1,000 texts, finished in 45.0s".to_owned(),
                format!(
                    "deep sweep[default]: 12,000/20,000 texts, 2 of 2 units running, running for 1m50s, 109 texts/s since it started, finishing in 1m10s, at {}, holding 3.50 GB",
                    at(70.0)
                ),
                format!(
                    "deep sweep[ss03]: 0/20,000 texts, queued, finishing in 3m15s, at {}",
                    at(195.0)
                ),
            ]
        );
        progress.observe(2, 4_000, 125.0, None);
        progress.finish(1, 125.0, 10_000, None);
        progress.observe(3, 300, 130.0, Some(125.0));
        progress.observe(2, 4_500, 130.0, None);
        let later = progress.report(
            130.0,
            wall + 15.0,
            &[(2, None), (3, Some(500_000_000))],
            None,
        );
        assert!(
            later[0].contains("187 texts/s since the last report"),
            "{}",
            later[0]
        );
        assert!(later[0].ends_with("1 worker holds 0.50 GB, swap unreadable"));
        assert!(later[2].starts_with(
            "deep sweep[default]: 14,500/20,000 texts, 1 of 2 units running, 1 finished,"
        ));
        assert!(later[2].contains("167 texts/s since the last report"));
        assert!(later[2].ends_with("footprint unreadable"));
        assert!(later[3].starts_with(
            "deep sweep[ss03]: 300/20,000 texts, 1 of 2 units running, running for 5.0s,"
        ));
        assert!(later[3].ends_with("holding 0.50 GB"));
    }

    /// Counts take thousands separators, and durations switch to minutes at 59.95 seconds and to hours at an hour, rounding half to even.
    #[test]
    fn counts_and_durations_are_written_as_the_console_writes_them() {
        assert_eq!(fmt_count(0), "0");
        assert_eq!(fmt_count(999), "999");
        assert_eq!(fmt_count(1_000), "1,000");
        assert_eq!(fmt_count(12_345_678), "12,345,678");
        assert_eq!(fmt_duration(-3.0), "0.0s");
        assert_eq!(fmt_duration(59.94), "59.9s");
        assert_eq!(fmt_duration(59.95), "1m00s");
        assert_eq!(fmt_duration(90.5), "1m30s");
        assert_eq!(fmt_duration(91.5), "1m32s");
        assert_eq!(fmt_duration(3_599.4), "59m59s");
        assert_eq!(fmt_duration(3_599.5), "1h00m");
        assert_eq!(fmt_duration(7_384.0), "2h03m");
        assert_eq!(format_gb(1_250_000_000), "1.25");
        assert_eq!(format_gb(5_000_000), "0.01");
    }

    /// A report comes at each interval a reading reaches, never one per reading.
    #[test]
    fn a_report_is_due_once_an_interval() {
        let mut reports = Reports::new(Progress::new(&[], 1, 10.0, utc), 5.0);
        assert!((reports.due(11.0) - 4.0).abs() < 1e-12);
        assert!(!reports.take_due(14.9));
        assert!(reports.take_due(15.0));
        assert!(!reports.take_due(19.0));
        assert!(reports.take_due(31.0));
        assert!((reports.due(31.0) - 4.0).abs() < 1e-12);
    }
}
