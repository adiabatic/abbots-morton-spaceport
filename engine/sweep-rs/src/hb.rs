//! The binding to HarfBuzz: the shaper the conformance sweeps compare settlement with, at the version the Python `Shaper` runs (`build.rs` says where the source comes from). A call into C is `unsafe`, and this module, [`crate::peak`], [`crate::stop_signal`], [`crate::store_lock`], [`crate::rename_swap`] and [`crate::sweep_proc`] are the only ones of the crate that allow it (`main.rs` denies it everywhere else), each behind an interface that is safe to call.
//!
//! [`Shaper`] shapes as the engine suite's uharfbuzz shaper does (`Shaper._shaped` in `engine/test_shaper.py`), call for call: one font object over the file's first face, one reused buffer at the cluster level the shaper was opened with ([`ClusterLevel`]), the text added as UTF-32 so that a cluster is an index into the text's code points, guessed segment properties, and `hb_shape` with the caller's features. `shape` and `sweep-font` open it at `MONOTONE_CHARACTERS`, as `shapers.py` sets it, so that each input character keeps its own cluster; `review-scan`, `check-pins` and `check-texts` open it at HarfBuzz's default cluster level, `MONOTONE_GRAPHEMES`, leaving the buffer as HarfBuzz sets it. [`Features`] builds the feature list as uharfbuzz's `shape` does from a `{tag: value}` dict: `hb_feature_from_string` over the tag, then the value.
//!
//! HarfBuzz is compiled thread-safe (`build.rs` leaves out the `HB_NO_MT` uharfbuzz passes), so threads that each hold font and buffer objects of their own may shape at once: what they share is HarfBuzz's process-wide lazy state (the default Unicode functions, the shaper list, the language list), which that build guards. A [`Shaper`] holds raw pointers and is therefore neither `Send` nor `Sync`: a thread that shapes opens shapers of its own, as each worker of `review-scan` does ([`mod@crate::review_scan`]).

#![allow(unsafe_code)]

use std::ffi::{CStr, CString, c_char, c_int, c_uint};
use std::path::Path;

#[repr(C)]
struct HbBlob {
    _opaque: [u8; 0],
}

#[repr(C)]
struct HbFace {
    _opaque: [u8; 0],
}

#[repr(C)]
struct HbFont {
    _opaque: [u8; 0],
}

#[repr(C)]
struct HbBuffer {
    _opaque: [u8; 0],
}

/// `hb_feature_t`.
#[repr(C)]
#[derive(Clone, Copy, Default)]
struct HbFeature {
    tag: u32,
    value: u32,
    start: c_uint,
    end: c_uint,
}

/// `hb_glyph_info_t`. After shaping, `codepoint` is the glyph id.
#[repr(C)]
struct HbGlyphInfo {
    codepoint: u32,
    mask: u32,
    cluster: u32,
    var1: u32,
    var2: u32,
}

/// `hb_glyph_position_t`.
#[repr(C)]
struct HbGlyphPosition {
    x_advance: i32,
    y_advance: i32,
    x_offset: i32,
    y_offset: i32,
    var: u32,
}

/// The cluster level a [`Shaper`] sets on its buffer before each text.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ClusterLevel {
    /// `HB_BUFFER_CLUSTER_LEVEL_MONOTONE_GRAPHEMES`, HarfBuzz's default: a grapheme's continuation characters join the cluster of the character they continue.
    MonotoneGraphemes,
    /// `HB_BUFFER_CLUSTER_LEVEL_MONOTONE_CHARACTERS`: each input character keeps a cluster of its own until a substitution merges it.
    MonotoneCharacters,
}

impl ClusterLevel {
    fn value(self) -> c_int {
        match self {
            Self::MonotoneGraphemes => 0,
            Self::MonotoneCharacters => 1,
        }
    }
}

unsafe extern "C" {
    fn hb_version_string() -> *const c_char;
    fn hb_blob_create_from_file_or_fail(file_name: *const c_char) -> *mut HbBlob;
    fn hb_blob_destroy(blob: *mut HbBlob);
    fn hb_face_create(blob: *mut HbBlob, index: c_uint) -> *mut HbFace;
    fn hb_face_destroy(face: *mut HbFace);
    fn hb_face_get_glyph_count(face: *const HbFace) -> c_uint;
    fn hb_font_create(face: *mut HbFace) -> *mut HbFont;
    fn hb_font_destroy(font: *mut HbFont);
    fn hb_buffer_create() -> *mut HbBuffer;
    fn hb_buffer_destroy(buffer: *mut HbBuffer);
    fn hb_buffer_clear_contents(buffer: *mut HbBuffer);
    fn hb_buffer_set_cluster_level(buffer: *mut HbBuffer, level: c_int);
    fn hb_buffer_add_utf32(
        buffer: *mut HbBuffer,
        text: *const u32,
        text_length: c_int,
        item_offset: c_uint,
        item_length: c_int,
    );
    fn hb_buffer_guess_segment_properties(buffer: *mut HbBuffer);
    fn hb_buffer_allocation_successful(buffer: *mut HbBuffer) -> c_int;
    fn hb_buffer_get_glyph_infos(buffer: *mut HbBuffer, length: *mut c_uint) -> *mut HbGlyphInfo;
    fn hb_buffer_get_glyph_positions(
        buffer: *mut HbBuffer,
        length: *mut c_uint,
    ) -> *mut HbGlyphPosition;
    fn hb_feature_from_string(text: *const c_char, len: c_int, feature: *mut HbFeature) -> c_int;
    fn hb_shape(
        font: *mut HbFont,
        buffer: *mut HbBuffer,
        features: *const HbFeature,
        num_features: c_uint,
    );
}

/// The linked HarfBuzz's version, as `uharfbuzz.version_string()` gives the wheel's.
pub fn version() -> &'static str {
    // SAFETY: `hb_version_string` returns a pointer to a NUL-terminated string constant in the library's static data, valid for the life of the process.
    let text = unsafe { CStr::from_ptr(hb_version_string()) };
    text.to_str().expect("HarfBuzz spells its version in ASCII")
}

/// One shaped slot: the fields `Shaper.shape` returns for it, less the glyph's name, which is the font's glyph order at `id`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Glyph {
    pub id: u32,
    /// The index, among the text's code points, of the character this slot came from.
    pub cluster: u32,
    pub x_advance: i32,
    pub y_advance: i32,
    pub x_offset: i32,
    pub y_offset: i32,
}

/// A feature list for [`Shaper::shape`].
#[derive(Clone, Default)]
pub struct Features {
    list: Vec<HbFeature>,
}

impl Features {
    /// The features `on`, each with value 1 over the whole buffer, then the features `off`, each with value 0, in the order given. A tag HarfBuzz cannot read is an error.
    pub fn new(on: &[&str], off: &[&str]) -> Result<Self, String> {
        let mut list = Vec::with_capacity(on.len() + off.len());
        for (tags, value) in [(on, 1), (off, 0)] {
            for tag in tags {
                let length = c_int::try_from(tag.len())
                    .map_err(|_| format!("the feature tag {tag:?} is too long"))?;
                let mut feature = HbFeature::default();
                // SAFETY: `tag` points at `length` readable bytes, which HarfBuzz reads without needing a terminator, and `feature` is a valid `hb_feature_t` to write.
                let read = unsafe {
                    hb_feature_from_string(tag.as_ptr().cast::<c_char>(), length, &mut feature)
                };
                if read == 0 {
                    return Err(format!("HarfBuzz cannot read the feature tag {tag:?}"));
                }
                feature.value = value;
                list.push(feature);
            }
        }
        Ok(Self { list })
    }

    /// How many features the list turns on.
    #[cfg(test)]
    pub fn on(&self) -> usize {
        self.list
            .iter()
            .filter(|feature| feature.value == 1)
            .count()
    }
}

/// HarfBuzz over one font file, with one reused buffer.
pub struct Shaper {
    font: *mut HbFont,
    buffer: *mut HbBuffer,
    glyph_count: u32,
    level: ClusterLevel,
}

impl Shaper {
    /// Opens the first face of the font file at `path`, to shape at the cluster level `level`. A file that cannot be read is an error, and so is one with no glyphs, which is what HarfBuzz makes of a file that is not a font.
    pub fn open(path: &Path, level: ClusterLevel) -> Result<Self, String> {
        let name = path
            .to_str()
            .and_then(|text| CString::new(text).ok())
            .ok_or_else(|| format!("{}: not a path HarfBuzz can open", path.display()))?;
        // SAFETY: `name` is NUL-terminated and outlives the call. The blob is checked for null before use. `hb_face_create` and `hb_font_create` never return null (on failure they return an inert empty object) and each takes its own reference to what it is built from, so the blob and the face are released here and live as long as the font does.
        let (font, glyph_count) = unsafe {
            let blob = hb_blob_create_from_file_or_fail(name.as_ptr());
            if blob.is_null() {
                return Err(format!("{}: HarfBuzz cannot read the file", path.display()));
            }
            let face = hb_face_create(blob, 0);
            hb_blob_destroy(blob);
            let glyph_count = hb_face_get_glyph_count(face);
            let font = hb_font_create(face);
            hb_face_destroy(face);
            (font, glyph_count)
        };
        // SAFETY: `hb_buffer_create` never returns null; an allocation failure gives the inert empty buffer, which `shape` reports through `hb_buffer_allocation_successful`.
        let buffer = unsafe { hb_buffer_create() };
        // Built before the glyph count is checked, so that a refused font is released by `Drop`.
        let shaper = Self {
            font,
            buffer,
            glyph_count,
            level,
        };
        if glyph_count == 0 {
            return Err(format!(
                "{}: HarfBuzz finds no glyphs in the file",
                path.display()
            ));
        }
        Ok(shaper)
    }

    /// How many glyphs the font's face holds, which is the length of its glyph order.
    pub fn glyph_count(&self) -> u32 {
        self.glyph_count
    }

    /// Shapes `text`, a run of code points, with `features`, and leaves the shaped slots in `out` in buffer order, replacing what it held.
    pub fn shape(
        &mut self,
        text: &[u32],
        features: &Features,
        out: &mut Vec<Glyph>,
    ) -> Result<(), String> {
        out.clear();
        let length =
            c_int::try_from(text.len()).map_err(|_| "the text is too long to shape".to_owned())?;
        let feature_count = c_uint::try_from(features.list.len())
            .map_err(|_| "too many features to shape with".to_owned())?;
        // SAFETY: `self.font` and `self.buffer` are the live objects `open` created, and `&mut self` means no other call is using them. `text` holds `length` code points and `features.list` holds `feature_count` features; HarfBuzz reads both during the calls and keeps neither pointer. The two arrays the buffer returns hold `count` and `position_count` elements and stay valid until the buffer is next changed, which is after this block has copied them out.
        unsafe {
            hb_buffer_clear_contents(self.buffer);
            hb_buffer_set_cluster_level(self.buffer, self.level.value());
            hb_buffer_add_utf32(self.buffer, text.as_ptr(), length, 0, length);
            hb_buffer_guess_segment_properties(self.buffer);
            hb_shape(
                self.font,
                self.buffer,
                features.list.as_ptr(),
                feature_count,
            );
            if hb_buffer_allocation_successful(self.buffer) == 0 {
                return Err("HarfBuzz ran out of memory while shaping".to_owned());
            }
            let mut count: c_uint = 0;
            let infos = hb_buffer_get_glyph_infos(self.buffer, &mut count);
            let mut position_count: c_uint = 0;
            let positions = hb_buffer_get_glyph_positions(self.buffer, &mut position_count);
            if count == 0 {
                return Ok(());
            }
            if position_count != count || infos.is_null() || positions.is_null() {
                return Err("HarfBuzz returned no positions for a shaped buffer".to_owned());
            }
            let infos = std::slice::from_raw_parts(infos, count as usize);
            let positions = std::slice::from_raw_parts(positions, count as usize);
            out.extend(infos.iter().zip(positions).map(|(info, position)| Glyph {
                id: info.codepoint,
                cluster: info.cluster,
                x_advance: position.x_advance,
                y_advance: position.y_advance,
                x_offset: position.x_offset,
                y_offset: position.y_offset,
            }));
        }
        Ok(())
    }
}

impl Drop for Shaper {
    fn drop(&mut self) {
        // SAFETY: both pointers are the live objects `open` created, and nothing uses them after this.
        unsafe {
            hb_buffer_destroy(self.buffer);
            hb_font_destroy(self.font);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_version_is_dotted_numbers() {
        let parts: Vec<&str> = version().split('.').collect();
        assert_eq!(parts.len(), 3, "{}", version());
        assert!(
            parts.iter().all(|part| part.parse::<u32>().is_ok()),
            "{}",
            version()
        );
    }

    #[test]
    fn a_missing_file_is_an_error() {
        let error = Shaper::open(
            Path::new("/nonexistent/font.otf"),
            ClusterLevel::MonotoneCharacters,
        )
        .err()
        .expect("no such file");
        assert!(error.contains("cannot read"), "{error}");
    }

    #[test]
    fn a_feature_list_keeps_its_order_and_values() {
        let features = Features::new(&["ss03", "ss05"], &["kern"]).expect("three tags");
        let values: Vec<u32> = features.list.iter().map(|feature| feature.value).collect();
        assert_eq!(values, [1, 1, 0]);
        let tags: Vec<[u8; 4]> = features
            .list
            .iter()
            .map(|feature| feature.tag.to_be_bytes())
            .collect();
        assert_eq!(tags, [*b"ss03", *b"ss05", *b"kern"]);
    }
}
