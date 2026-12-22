use super::*;

#[test]
fn a_cell_reprs_as_its_dataclass_does() {
    let mut one = cell("qsTea", "full", None, Some("baseline"));
    assert_eq!(
        repr_cell(&one),
        "CellId(rune='qsTea', stance='full', entry=None, exit='baseline', adjustments=())"
    );
    one.adjustments = vec!["ex-ext-1".to_owned()];
    assert!(repr_cell(&one).ends_with("adjustments=('ex-ext-1',))"));
    assert!(checked_cell(&one).is_ok());
    one.adjustments.push("it's".to_owned());
    assert!(checked_cell(&one).is_err());
}
