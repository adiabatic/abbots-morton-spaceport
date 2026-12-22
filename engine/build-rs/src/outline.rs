//! A pixel glyph's outline: one rectangle per filled pixel of its bitmap ([`rectangles`]), and the union of the rectangles traced into contours ([`union_contours`]).
//!
//! The union is traced on the grid of the rectangles' own edge coordinates, so it is exact. Each contour keeps the filled area on its left: outer contours run counter-clockwise and holes clockwise, the PostScript direction a CFF font uses. A contour holds only the points where it turns, starts at its lowest, then leftmost point, and does not repeat that point at its end, and the contours are sorted by their first points, then by their points in order. Where two filled areas meet only at a corner, as diagonal pixels in Regular do, the trace turns left, so each area keeps a contour of its own and the two contours share that point. Two contours therefore never overlap or share an edge, and consecutive edges of a contour are always one horizontal and one vertical.

use std::collections::{BTreeMap, BTreeSet};

/// A point in font units.
pub type Point = (i64, i64);
/// A rectangle in font units: its lower-left corner, its width and its height.
pub type Rectangle = (i64, i64, i64, i64);

/// Unit steps in the compressed grid, in counter-clockwise order, so turning left from step `s` gives step `(s + 1) % 4`.
const STEPS: [(i64, i64); 4] = [(1, 0), (0, 1), (-1, 0), (0, -1)];

/// A bitmap row: `#` is filled and a space is not. The compile refuses a row that holds any other character ([`stray_pixel`]) before it draws one.
pub fn parse_row(row: &str) -> Vec<bool> {
    row.chars().map(|ch| ch == '#').collect()
}

/// The first of `rows` that holds a character other than `#` and a space: its index from the top, and the end of a message that begins with the glyph's name, which gives the row and the character. `None` when every row can be drawn.
pub fn stray_pixel(rows: &[String]) -> Option<(usize, String)> {
    rows.iter().enumerate().find_map(|(index, row)| {
        let stray = row.chars().find(|ch| !matches!(ch, '#' | ' '))?;
        Some((
            index,
            format!("row {index}, {row:?}, holds {stray:?}, where a pixel is `#` for ink or a space for blank"),
        ))
    })
}

/// One rectangle in font units for each filled pixel of `bitmap` (rows top first), with y = 0 at the baseline: `y_offset` is in pixels, so 0 puts the bottom row on the baseline and -3 puts it three pixels below. The rectangles run row by row from the top, each row left to right.
pub fn rectangles(
    bitmap: &[Vec<bool>],
    pixel_width: i64,
    pixel_height: i64,
    y_offset: i64,
) -> Vec<Rectangle> {
    let height = bitmap.len() as i64;
    let mut found = Vec::new();
    for (row_index, row) in bitmap.iter().enumerate() {
        let y = (y_offset + height - 1 - row_index as i64) * pixel_height;
        for (column, filled) in row.iter().enumerate() {
            if *filled {
                found.push((column as i64 * pixel_width, y, pixel_width, pixel_height));
            }
        }
    }
    found
}

/// The outline of the union of `rectangles` as closed contours of corner points (the module docs say which contours, in which order, from which point).
pub fn union_contours(rectangles: &[Rectangle]) -> Vec<Vec<Point>> {
    let xs: Vec<i64> = rectangles
        .iter()
        .flat_map(|&(x, _, w, _)| [x, x + w])
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    let ys: Vec<i64> = rectangles
        .iter()
        .flat_map(|&(_, y, _, h)| [y, y + h])
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    let column_of = |x: i64| xs.binary_search(&x).expect("an edge of a rectangle") as i64;
    let row_of = |y: i64| ys.binary_search(&y).expect("an edge of a rectangle") as i64;
    let mut filled: BTreeSet<(i64, i64)> = BTreeSet::new();
    for &(x, y, w, h) in rectangles {
        for i in column_of(x)..column_of(x + w) {
            for j in row_of(y)..row_of(y + h) {
                filled.insert((i, j));
            }
        }
    }

    // The steps leaving each vertex along a boundary edge of the filled cells, each directed so its filled cell is on its left. Only a vertex where two filled cells meet at their corners alone has two.
    let mut steps_from: BTreeMap<(i64, i64), Vec<usize>> = BTreeMap::new();
    for &(i, j) in &filled {
        if !filled.contains(&(i, j - 1)) {
            steps_from.entry((i, j)).or_default().push(0);
        }
        if !filled.contains(&(i + 1, j)) {
            steps_from.entry((i + 1, j)).or_default().push(1);
        }
        if !filled.contains(&(i, j + 1)) {
            steps_from.entry((i + 1, j + 1)).or_default().push(2);
        }
        if !filled.contains(&(i - 1, j)) {
            steps_from.entry((i, j + 1)).or_default().push(3);
        }
    }

    // Prefer a left turn, then straight on, then a right turn; the boundary never doubles back.
    let next_edge = |(vertex, step): ((i64, i64), usize)| -> ((i64, i64), usize) {
        let (dx, dy) = STEPS[step];
        let end = (vertex.0 + dx, vertex.1 + dy);
        let options = &steps_from[&end];
        let chosen = *options
            .iter()
            .min_by_key(|&&option| (step as i64 + 1 - option as i64).rem_euclid(4))
            .expect("a boundary vertex has a step leaving it");
        (end, chosen)
    };

    let mut unvisited: BTreeSet<((i64, i64), usize)> = steps_from
        .iter()
        .flat_map(|(vertex, steps)| steps.iter().map(move |step| (*vertex, *step)))
        .collect();
    let edges = unvisited.len();
    let mut contours: Vec<Vec<Point>> = Vec::new();
    while let Some(&first) = unvisited.first() {
        let mut cycle = vec![first];
        let mut edge = next_edge(first);
        while edge != first {
            assert!(cycle.len() <= edges, "a boundary trace closes");
            cycle.push(edge);
            edge = next_edge(edge);
        }
        for edge in &cycle {
            unvisited.remove(edge);
        }
        // A vertex is a corner when the edge leaving it turns away from the edge arriving at it.
        let corners: Vec<((i64, i64), usize)> = (0..cycle.len())
            .filter(|&k| cycle[k].1 != cycle[(k + cycle.len() - 1) % cycle.len()].1)
            .map(|k| cycle[k])
            .collect();
        let start = (0..corners.len())
            .min_by_key(|&k| (corners[k].0.1, corners[k].0.0, corners[k].1))
            .expect("a closed rectilinear boundary turns");
        contours.push(
            corners[start..]
                .iter()
                .chain(&corners[..start])
                .map(|&((i, j), _)| (xs[i as usize], ys[j as usize]))
                .collect(),
        );
    }
    contours.sort_by(|a, b| (a[0].1, a[0].0, a).cmp(&(b[0].1, b[0].0, b)));
    contours
}

#[cfg(test)]
mod tests {
    use super::*;

    fn grid(rows: &[&str]) -> Vec<Vec<bool>> {
        rows.iter().map(|row| parse_row(row)).collect()
    }

    #[test]
    fn a_bitmap_is_a_rectangle_per_filled_pixel_from_its_bottom_row_up() {
        let bitmap = grid(&["# ", " #"]);
        assert_eq!(
            rectangles(&bitmap, 50, 50, 0),
            vec![(0, 50, 50, 50), (50, 0, 50, 50)]
        );
        assert_eq!(
            rectangles(&bitmap, 50, 50, -3),
            vec![(0, -100, 50, 50), (50, -150, 50, 50)]
        );
    }

    #[test]
    fn one_rectangle_is_one_counter_clockwise_contour_from_its_lower_left() {
        assert_eq!(
            union_contours(&[(50, 0, 200, 250)]),
            vec![vec![(50, 0), (250, 0), (250, 250), (50, 250)]]
        );
    }

    #[test]
    fn adjacent_pixels_merge_and_a_hole_runs_clockwise() {
        let ring = grid(&["###", "# #", "###"]);
        let contours = union_contours(&rectangles(&ring, 50, 50, 0));
        assert_eq!(
            contours,
            vec![
                vec![(0, 0), (150, 0), (150, 150), (0, 150)],
                vec![(50, 50), (50, 100), (100, 100), (100, 50)],
            ]
        );
    }

    /// Diagonal pixels each keep a contour of their own, which share the corner they meet at; Bold's widened pixels overlap and merge into one.
    #[test]
    fn diagonal_pixels_keep_their_own_contours_until_bold_merges_them() {
        let diagonal = grid(&["# ", " #"]);
        let regular = rectangles(&diagonal, 50, 50, 0);
        assert_eq!(
            union_contours(&regular),
            vec![
                vec![(50, 0), (100, 0), (100, 50), (50, 50)],
                vec![(0, 50), (50, 50), (50, 100), (0, 100)],
            ]
        );
        let bold: Vec<Rectangle> = regular
            .iter()
            .map(|&(x, y, w, h)| (x, y, w + 25, h))
            .collect();
        assert_eq!(
            union_contours(&bold),
            vec![vec![
                (50, 0),
                (125, 0),
                (125, 50),
                (75, 50),
                (75, 100),
                (0, 100),
                (0, 50),
                (50, 50),
            ]]
        );
    }

    #[test]
    fn nothing_filled_is_no_contour() {
        assert!(union_contours(&[]).is_empty());
        assert!(rectangles(&grid(&["   "]), 50, 50, 0).is_empty());
    }
}
