//! Data contracts shared by the parser, desktop reader and planner.

pub const VERSION: &str = concat!("v", env!("CARGO_PKG_VERSION"));

#[derive(Default, Clone, Debug, PartialEq)]
pub struct Target {
    pub id: Option<u32>,
    pub name: String,
    pub role: String,
    pub point: Option<(f64, f64)>,
    pub near: String,
    pub said: String,
}

#[derive(Default, Clone, Debug, PartialEq)]
pub struct Action {
    pub verb: String,
    pub target: Option<Target>,
    pub target2: Option<Target>,
    pub text: String,
    pub amount: u32,
    pub words: Vec<String>,
    pub raw: String,
    pub shape: String,
    pub colour: String,
    pub size: f32,
    pub points: Vec<(f64, f64)>,
    pub more: Vec<Target>,
}

#[derive(Default, Copy, Clone, Debug, PartialEq, Eq)]
pub struct Rect(pub i32, pub i32, pub i32, pub i32);

impl Rect {
    pub fn center(self) -> (i32, i32) {
        (self.0.midpoint(self.2), self.1.midpoint(self.3))
    }
    pub fn width(self) -> i32 {
        self.2.saturating_sub(self.0).max(0)
    }
    pub fn height(self) -> i32 {
        self.3.saturating_sub(self.1).max(0)
    }
}

#[derive(Default, Clone, Debug)]
pub struct Control {
    pub id: u32,
    pub role: String,
    pub name: String,
    pub value: String,
    pub bounds: Rect,
    pub focused: bool,
    pub selected: bool,
    pub password: bool,
    pub automation_id: String,
}

#[derive(Default, Clone, Debug)]
pub struct Scene {
    pub hwnd: isize,
    pub title: String,
    pub bounds: Rect,
    pub controls: Vec<Control>,
}

pub fn is_valid_version(tag: &str) -> bool {
    let Some(t) = tag.strip_prefix('v') else {
        return false;
    };
    let mut parts = t.split('.');
    let major = parts.next().unwrap_or_default();
    !major.is_empty()
        && (major == "0" || !major.starts_with('0'))
        && major.bytes().all(|b| b.is_ascii_digit())
        && (0..2).all(|_| {
            parts
                .next()
                .is_some_and(|p| p.len() == 1 && p.as_bytes()[0].is_ascii_digit())
        })
        && parts.next().is_none()
}

/// Increment decimal digits directly so the major component has no machine-word limit.
pub fn next_version(tag: &str) -> Option<String> {
    if !is_valid_version(tag) {
        return None;
    }
    let mut out = tag.as_bytes().to_vec();
    for b in out[1..].iter_mut().rev() {
        if *b == b'.' {
            continue;
        }
        if *b < b'9' {
            *b += 1;
            return String::from_utf8(out).ok();
        }
        *b = b'0';
    }
    out.insert(1, b'1');
    String::from_utf8(out).ok()
}

#[test]
fn version_policy() {
    assert!(is_valid_version(VERSION));
    for (from, to) in [
        ("v0.9.9", "v1.0.0"),
        ("v1.0.9", "v1.1.0"),
        ("v2.9.9", "v3.0.0"),
        ("v9.9.9", "v10.0.0"),
        ("v99999999999999999999.9.9", "v100000000000000000000.0.0"),
    ] {
        assert_eq!(next_version(from).as_deref(), Some(to));
    }
    for bad in [
        "1.2.3",
        "v01.0.0",
        "v1.0.10",
        "v1.10.0",
        "v.1.2",
        "v3.1.0-beta",
    ] {
        assert_eq!(next_version(bad), None);
    }
}
