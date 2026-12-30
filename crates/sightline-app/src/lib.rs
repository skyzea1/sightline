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
    let margin = (6. * scale).round() as i32;
    let max_y = (screen.3 - h - margin).max(screen.1 + margin);
    let below = top + height + gap;
    (
        x.clamp(screen.0 + margin, (screen.2 - w - margin).max(screen.0 + margin)),
        if below <= max_y {
            below
        } else {
            // Keep the footer accessible when the panel has to flip.
            (top + height - (40. * scale) as i32 - h - gap).clamp(screen.1 + margin, max_y)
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
    assert_eq!(popup(30, 400, 400, 300, 1, screen, 1.), (91, 487));
    assert_eq!(popup(0, 0, 390, 590, 0, screen, 1.), (6, 597));
    assert_eq!(popup(680, 0, 390, 590, 2, screen, 1.), (716, 597));
}
