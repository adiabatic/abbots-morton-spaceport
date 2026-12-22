//! The marker copies (`model.relevant_marker_features`, `model.marker_glyph_name`, `minting.marker_states`, `model.locked_glyph_name`), which glyph minting names ([`crate::mint`]) and the GSUB emission substitutes and renames into ([`crate::emit_gsub`]).
//!
//! A rune's marker features are the sets its unlocks name and each set one of its own policy records is gated on that no rune's unlock names, sorted. A marker copy stands for a non-empty subset of them, `<rune>.<the subset's features sorted, joined by _>` (`qsTea.ss03_ss05`), the subsets in mask order (bit `k` for the `k`th feature), and every raw glyph has a locked copy, `<name>.noentry`.

use ams_kernel::hash::{HashMap, HashSet};

use crate::view::View;

/// The suffix of a locked copy's name.
pub const LOCKED_SUFFIX: &str = ".noentry";
/// `model.MARKER_TAG_SEPARATOR`: what stands between a rune and its sets in a raw label that names them.
pub const TAG_SEPARATOR: char = '@';
/// `emit_gsub.EVERY_SET`: the name of the one table that covers every combination of the stylistic sets. It is not a configuration's name.
pub const EVERY_SET: &str = "every-set";

/// Each rune's marker features, `model.ResolvedSpec.marker_features`: the sets its unlocks name, and each set one of its own policy records is gated on that no rune's unlock names, sorted.
pub fn marker_features(view: View<'_>) -> HashMap<String, Vec<String>> {
    let mut unlocks: Vec<(&str, Vec<&str>)> = Vec::new();
    let mut every: HashSet<&str> = HashSet::default();
    for (name, rune) in view.runes() {
        let mut features = Vec::new();
        for (_, stance) in rune.stances.iter() {
            for unlock in &stance.surface.unlocks {
                let feature = view.text(unlock.feature);
                every.insert(feature);
                features.push(feature);
            }
        }
        unlocks.push((name, features));
    }
    let mut markers = HashMap::default();
    for ((name, rune), (_, own)) in view.runes().zip(&unlocks) {
        let mut features: Vec<String> = own.iter().map(|feature| (*feature).to_owned()).collect();
        let policy = &rune.policy;
        for record in policy
            .refuse
            .iter()
            .chain(&policy.prefer)
            .chain(&policy.extend)
            .chain(&policy.contract)
            .chain(&policy.resolve)
        {
            if let Some(feature) = record.when.feature.map(|feature| view.text(feature))
                && !every.contains(feature)
            {
                features.push(feature.to_owned());
            }
        }
        features.sort();
        features.dedup();
        if !features.is_empty() {
            markers.insert(name.to_owned(), features);
        }
    }
    markers
}

/// `model.marker_glyph_name`: the rune, a dot and the active features sorted and joined by `_`, or the bare rune with none.
pub fn marker_glyph_name(rune: &str, active: &[&str]) -> String {
    if active.is_empty() {
        return rune.to_owned();
    }
    let mut sorted = active.to_vec();
    sorted.sort_unstable();
    format!("{rune}.{}", sorted.join("_"))
}

/// `minting.marker_states`: each marker copy of the rune with the features it stands for, one for each non-empty subset of `features` in mask order.
pub fn marker_states(rune: &str, features: &[String]) -> Vec<(String, Vec<String>)> {
    (1usize..(1 << features.len()))
        .map(|mask| {
            let state: Vec<String> = features
                .iter()
                .enumerate()
                .filter(|(bit, _)| mask & (1 << bit) != 0)
                .map(|(_, feature)| feature.clone())
                .collect();
            let active: Vec<&str> = state.iter().map(String::as_str).collect();
            (marker_glyph_name(rune, &active), state)
        })
        .collect()
}

/// `model.locked_glyph_name`: the name of a raw glyph's locked copy.
pub fn locked(name: &str) -> String {
    format!("{name}{LOCKED_SUFFIX}")
}

/// The marker substitutions (`emit_gsub._marker_lookups`): each set's lines and source-to-target pairs, in the order the sets first appear over the runes, and every marker copy with its rune, in the runes' order.
pub struct MarkerLookups {
    pub lines: Vec<(String, Vec<String>)>,
    pub glyphs: Vec<(String, String)>,
    pub pairs: Vec<(String, Vec<(String, String)>)>,
}

/// Each rune's marker features (`model.relevant_marker_features`) and the spec's runes in order.
pub struct Markers<'s> {
    pub runes: Vec<&'s str>,
    pub features: HashMap<String, Vec<String>>,
}

impl<'s> Markers<'s> {
    pub fn new(view: View<'s>) -> Self {
        Self {
            runes: view.runes().map(|(name, _)| name).collect(),
            features: marker_features(view),
        }
    }

    /// The rune's marker features, sorted, none for a rune with none or no rune.
    pub fn of(&self, rune: &str) -> &[String] {
        self.features.get(rune).map_or(&[], Vec::as_slice)
    }

    /// `model.raw_rename_map`: for each rune with a marker feature `features` sets, in the spec's order, the rune to its marker copy and its locked copy to the copy's.
    pub fn renames(&self, features: &[&str]) -> Vec<(String, String)> {
        let mut renames = Vec::new();
        for rune in &self.runes {
            let relevant: Vec<&str> = self
                .of(rune)
                .iter()
                .map(String::as_str)
                .filter(|feature| features.contains(feature))
                .collect();
            if relevant.is_empty() {
                continue;
            }
            let marker = marker_glyph_name(rune, &relevant);
            renames.push(((*rune).to_owned(), marker.clone()));
            renames.push((locked(rune), locked(&marker)));
        }
        renames
    }

    /// `emit_gsub.every_set_renames`: for each raw label of the table [`EVERY_SET`] that names a letter's sets, the marker copy it stands for, and for the label's locked form the copy's locked copy, in the spec's order and each rune's in mask order. A label is the rune, [`TAG_SEPARATOR`] and the sets in name order joined by `_`. The bare rune, with no set on, is its own glyph and is not listed.
    pub fn every_set_renames(&self) -> Vec<(String, String)> {
        let mut renames = Vec::new();
        for rune in &self.runes {
            for (glyph, state) in marker_states(rune, self.of(rune)) {
                let label = format!("{rune}{TAG_SEPARATOR}{}", state.join("_"));
                renames.push((locked(&label), locked(&glyph)));
                renames.push((label, glyph));
            }
        }
        renames
    }

    /// `emit_gsub._marker_lookups`, as [`MarkerLookups`] holds it.
    pub fn lookups(&self) -> MarkerLookups {
        let mut lines: Vec<(String, Vec<String>)> = Vec::new();
        let mut pairs: Vec<(String, Vec<(String, String)>)> = Vec::new();
        let mut glyphs = Vec::new();
        for rune in &self.runes {
            let relevant = self.of(rune);
            if relevant.is_empty() {
                continue;
            }
            for (glyph, _) in marker_states(rune, relevant) {
                glyphs.push((glyph, (*rune).to_owned()));
            }
            for (index, feature) in relevant.iter().enumerate() {
                let earlier = &relevant[..index];
                let slot = match lines.iter().position(|(held, _)| held == feature) {
                    Some(slot) => slot,
                    None => {
                        lines.push((feature.clone(), Vec::new()));
                        pairs.push((feature.clone(), Vec::new()));
                        lines.len() - 1
                    }
                };
                for mask in 0usize..(1 << earlier.len()) {
                    let state: Vec<&str> = earlier
                        .iter()
                        .enumerate()
                        .filter(|(bit, _)| mask & (1 << bit) != 0)
                        .map(|(_, feature)| feature.as_str())
                        .collect();
                    let source = marker_glyph_name(rune, &state);
                    let mut with = state.clone();
                    with.push(feature);
                    let target = marker_glyph_name(rune, &with);
                    lines[slot].1.push(format!("    sub {source} by {target};"));
                    pairs[slot].1.push((source, target));
                }
            }
        }
        MarkerLookups {
            lines,
            glyphs,
            pairs,
        }
    }
}

#[cfg(test)]
mod tests;
