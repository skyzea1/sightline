#![cfg(windows)]
slint::include_modules!();
include!(concat!(env!("OUT_DIR"), "/skills.rs"));

pub fn self_test(out: &std::path::Path) -> anyhow::Result<()> {
    let icon = include_bytes!("../../../sightline/sightline.ico");
    anyhow::ensure!(
        icon.starts_with(&[0, 0, 1, 0])
            && sightline_voice::SILERO.len() > 10000
            && !SKILLS.is_empty(),
        "missing bundled assets"
    );
    for skill in SKILLS {
        serde_json::from_str::<serde_json::Value>(skill)?;
    }
    std::fs::write(
        out,
        format!(
            "Sightline {} Windows x64\nsightline.ico OK\nsilero_vad_v6.onnx OK\n{} skills/*.game.json OK\n",
            sightline_types::VERSION,
            SKILLS.len()
        ),
    )?;
    Ok(())
}

pub fn popup(
    left: i32,
    top: i32,
    width: i32,
    height: i32,
    index: i32,
    screen: sightline_types::Rect,
    scale: f32,
) -> (i32, i32) {
    let w = (278. * scale) as i32;
    let h = (166. * scale) as i32;
    let gap = (7. * scale) as i32;
    let x = left + (width - w) * index.clamp(0, 2) / 2;
    let below = top + height + gap;
    (
        x.max(screen.0).min((screen.2 - w).max(screen.0)),
        if below + h <= screen.3 {
            below
        } else {
            (top - h - gap).max(screen.1)
        },
    )
}
#[test]
fn below_and_flip() {
    use sightline_types::Rect;
    let screen = Rect(0, 0, 1000, 800);
    for (i, x) in [(0, 30), (1, 91), (2, 152)] {
        assert_eq!(popup(30, 40, 400, 300, i, screen, 1.), (x, 347));
    }
    assert_eq!(popup(30, 400, 400, 300, 1, screen, 1.), (91, 227));
}
