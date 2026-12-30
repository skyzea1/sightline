//! Two premultiplied DIB layers. Only the pointer layer can be topmost.
use super::*;
use crate::capture::Dib;
use anyhow::Context;
use std::{
    sync::mpsc,
    time::{Duration, Instant},
};
use tiny_skia::{Color, FillRule, Paint, Path, PathBuilder, Pixmap, Stroke, Transform};
use windows::{
    Win32::{Graphics::Gdi::*, UI::HiDpi::GetDpiForWindow},
    core::w,
};

const GLOW_INTERVAL: Duration = Duration::from_millis(250);
const MIRAGE: [(f32, f32); 7] = [
    (0., 0.),
    (0., 19.5),
    (5.2, 15.),
    (9.4, 22.5),
    (12.4, 21.),
    (8.4, 13.5),
    (14.8, 13.),
];

#[derive(Clone, Copy)]
pub struct Options {
    pub cursor: bool,
    pub badge: bool,
    pub glow: bool,
}
impl Default for Options {
    fn default() -> Self {
        Self {
            cursor: true,
            badge: true,
            glow: true,
        }
    }
}
pub enum Command {
    Pin(Window),
    Move(Point, Option<Rect>, bool),
    Mark(Rect, String),
    Clear,
    Done,
    Configure(Options),
}
pub struct Overlay(mpsc::Sender<Command>);
impl Overlay {
    pub fn start(options: Options) -> Result<Self> {
        let (tx, rx) = mpsc::channel();
        let (ready, init) = mpsc::channel();
        std::thread::spawn(move || {
            let layers = Layer::new(false).and_then(|glow| Ok((glow, Layer::new(true)?)));
            match layers {
                Ok((glow, ghost)) => {
                    let _ = ready.send(Ok(()));
                    run(rx, options, glow, ghost);
                }
                Err(e) => {
                    let _ = ready.send(Err(e));
                }
            }
        });
        init.recv()??;
        Ok(Self(tx))
    }
    pub fn send(&self, c: Command) {
        let _ = self.0.send(c);
    }
}

struct Layer(HWND);
impl Drop for Layer {
    fn drop(&mut self) {
        unsafe {
            let _ = DestroyWindow(self.0);
        }
    }
}
impl Layer {
    fn new(top: bool) -> Result<Self> {
        let mut flags = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW;
        if top {
            flags |= WS_EX_TOPMOST;
        }
        unsafe {
            let layer = Self(CreateWindowExW(
                flags,
                w!("STATIC"),
                w!(""),
                WS_POPUP,
                0,
                0,
                0,
                0,
                None,
                None,
                None,
                None,
            )?);
            SetWindowDisplayAffinity(layer.0, WDA_EXCLUDEFROMCAPTURE)?;
            Ok(layer)
        }
    }
    fn hide(&self) {
        unsafe {
            let _ = ShowWindow(self.0, SW_HIDE);
        }
    }
    fn show(&self, pix: &Pixmap, (x, y): Point, pin: Option<Window>, opacity: u8) -> Result<()> {
        let size = SIZE {
            cx: pix.width() as i32,
            cy: pix.height() as i32,
        };
        let mut dib = Dib::new(size.cx, size.cy)?;
        for (dst, src) in dib
            .bytes()
            .as_chunks_mut::<4>()
            .0
            .iter_mut()
            .zip(pix.data().as_chunks::<4>().0.iter())
        {
            dst.copy_from_slice(&[src[2], src[1], src[0], src[3]]);
        }
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: opacity,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };
        unsafe {
            UpdateLayeredWindow(
                self.0,
                None,
                Some(&POINT { x, y }),
                Some(&size),
                Some(dib.dc),
                Some(&POINT::default()),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )?;
            let mut flags = SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOMOVE | SWP_NOSIZE;
            let after = if let Some(w) = pin {
                let prev = GetWindow(w.check()?, GW_HWNDPREV).unwrap_or(HWND_TOP);
                if prev == self.0 {
                    flags |= SWP_NOZORDER;
                    None
                } else if prev != HWND_TOP
                    && GetWindowLongW(prev, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST.0 != 0
                {
                    Some(HWND_NOTOPMOST)
                } else {
                    Some(prev)
                }
            } else {
                Some(HWND_TOPMOST)
            };
            SetWindowPos(self.0, after, 0, 0, 0, 0, flags)?;
        }
        Ok(())
    }
}

fn rounded(x: f32, y: f32, w: f32, h: f32, r: f32) -> Path {
    let r = r.min(w / 2.).min(h / 2.).max(0.);
    let mut p = PathBuilder::new();
    p.move_to(x + r, y);
    p.line_to(x + w - r, y);
    p.quad_to(x + w, y, x + w, y + r);
    p.line_to(x + w, y + h - r);
    p.quad_to(x + w, y + h, x + w - r, y + h);
    p.line_to(x + r, y + h);
    p.quad_to(x, y + h, x, y + h - r);
    p.line_to(x, y + r);
    p.quad_to(x, y, x + r, y);
    p.close();
    p.finish().unwrap()
}
fn paint(p: &mut Pixmap, path: &Path, rgb: u32, alpha: u8, width: f32) {
    let mut ink = Paint::default();
    ink.set_color(Color::from_rgba8(
        (rgb >> 16) as u8,
        (rgb >> 8) as u8,
        rgb as u8,
        alpha,
    ));
    if width > 0. {
        p.stroke_path(
            path,
            &ink,
            &Stroke {
                width,
                ..Default::default()
            },
            Transform::identity(),
            None,
        );
    } else {
        p.fill_path(path, &ink, FillRule::Winding, Transform::identity(), None);
    }
}

fn glow_frame(w: Window, t: f32, layer: &Layer) -> Result<()> {
    let r = w.bounds()?;
    let u = dpi(w);
    let d = (5. * u).ceil() as i32;
    let mut canvas = canvas(r.width() + 2 * d, r.height() + 2 * d)?;
    let path = rounded(
        d as f32,
        d as f32,
        r.width() as f32,
        r.height() as f32,
        10. * u,
    );
    let pulse = 0.55 + 0.45 * (t * 2.8).sin();
    let mix = |a: f32, b: f32| (a + (b - a) * pulse) as u32;
    let colour = (mix(56., 167.) << 16) | (mix(189., 139.) << 8) | mix(248., 250.);
    for (width, alpha) in [(6., 40), (3., 95), (1.4, 240)] {
        paint(&mut canvas, &path, colour, alpha, width * u);
    }
    layer.show(
        &canvas,
        (r.0 - d, r.1 - d),
        Some(w),
        (150. + 105. * pulse) as u8,
    )
}

fn dpi(w: Window) -> f32 {
    unsafe { GetDpiForWindow(w.raw()).clamp(96, 480) as f32 / 96. }
}
fn canvas(w: i32, h: i32) -> Result<Pixmap> {
    ensure!(
        w > 0 && h > 0 && w as i64 * h as i64 <= 64 * 1024 * 1024,
        "invalid overlay"
    );
    Pixmap::new(w as u32, h as u32).context("cannot allocate layer")
}

fn label(p: &mut Pixmap, pos: Point, u: f32, accent: u32, text: &str) -> Result<()> {
    let mut dib = Dib::new((240. * u) as i32, (24. * u) as i32)?;
    dib.bytes().fill(0);
    let mut size = SIZE::default();
    let words: Vec<_> = text
        .chars()
        .take(28)
        .collect::<String>()
        .encode_utf16()
        .collect();
    unsafe {
        let font = CreateFontW(
            (-13. * u) as i32,
            0,
            0,
            0,
            700,
            0,
            0,
            0,
            DEFAULT_CHARSET,
            OUT_DEFAULT_PRECIS,
            CLIP_DEFAULT_PRECIS,
            ANTIALIASED_QUALITY,
            0,
            w!("Segoe UI"),
        );
        let prev = SelectObject(dib.dc, font.into());
        SetBkMode(dib.dc, TRANSPARENT);
        SetTextColor(dib.dc, COLORREF(0xffffff));
        let _ = GetTextExtentPoint32W(dib.dc, &words, &mut size);
        let _ = TextOutW(dib.dc, 0, 0, &words);
        SelectObject(dib.dc, prev);
        let _ = DeleteObject(font.into());
    }
    let (x, y) = pos;
    let width = size.cx.min((240. * u) as i32);
    let path = rounded(x as f32, y as f32, width as f32 + 20. * u, 24. * u, 12. * u);
    paint(p, &path, accent, 62, 5. * u);
    paint(p, &path, 0x141822, 230, 0.);
    paint(p, &path, accent, 250, 1.4 * u);
    let stride = p.width() as i32;
    let mask = (240. * u) as i32;
    for (i, s) in dib.bytes().as_chunks::<4>().0.iter().enumerate() {
        let col = i as i32 % mask;
        if s[0] == 0 || col >= width {
            continue;
        }
        let px = x + (10. * u) as i32 + col;
        let py = y + ((24. * u) as i32 - size.cy) / 2 + i as i32 / mask;
        if px >= 0 && px < stride && py >= 0 && py < p.height() as i32 {
            let idx = ((py * stride + px) * 4) as usize;
            for ch in &mut p.data_mut()[idx..idx + 4] {
                *ch = (u32::from(*ch) * (255 - s[0] as u32) / 255 + s[0] as u32) as u8;
            }
        }
    }
    Ok(())
}

struct Glide {
    start: Instant,
    from: Point,
    to: Point,
    duration: f32,
    typing: bool,
    target: Option<Rect>,
}
impl Glide {
    fn position(&self) -> (Point, f32) {
        let t = self.start.elapsed().as_secs_f32();
        let progress = 1. - (1. - (t / self.duration).min(1.)).powi(3);
        let step = |a: i32, b: i32| a + ((b - a) as f32 * progress).round() as i32;
        (
            (step(self.from.0, self.to.0), step(self.from.1, self.to.1)),
            t - self.duration,
        )
    }
}

fn pointer(p: &mut Pixmap, tip: Point, u: f32, age: f32, typing: bool, badge: bool) -> Result<()> {
    let (x, y) = (tip.0 as f32, tip.1 as f32);
    let (accent, body, rim) = if typing {
        (0xa78bfa, 0x818cf8, 0x38bdf8)
    } else {
        (0x38bdf8, 0xc084fc, 0xf472b6)
    };
    let scale = u
        * (1.
            - 0.18
                * (age / 0.18)
                    .clamp(0., 1.)
                    .mul_add(std::f32::consts::PI, 0.)
                    .sin());
    for dt in [age, age - 0.085] {
        if (0.0..0.38).contains(&dt)
            && let Some(circle) = PathBuilder::from_circle(x, y, u * (5. + 56. * dt))
        {
            paint(p, &circle, accent, (210. * (1. - dt / 0.38)) as u8, 2. * u);
        }
    }
    let mut shape = PathBuilder::new();
    shape.move_to(x, y);
    for (a, b) in &MIRAGE[1..] {
        shape.line_to(x + a * scale, y + b * scale);
    }
    shape.close();
    let path = shape.finish().context("invalid cursor")?;
    paint(p, &path, accent, 60, 6. * u);
    paint(p, &path, body, 225, 0.);
    paint(p, &path, rim, 230, 1.25 * u);
    if badge {
        label(
            p,
            (tip.0 + (16. * u) as i32, tip.1 + (20. * u) as i32),
            u,
            accent,
            "Sightline",
        )?;
    }
    Ok(())
}

fn render(
    layer: &Layer,
    w: Window,
    g: Option<&Glide>,
    marks: &[(Rect, String)],
    opts: Options,
    opacity: u8,
) -> Result<()> {
    w.check()?;
    let u = dpi(w);
    let visible = g.filter(|a| opts.cursor && w.uncovered(a.position().0));
    if visible.is_none() && marks.is_empty() {
        layer.hide();
        return Ok(());
    }
    let mut r = if let Some(anim) = visible {
        let ((x, y), _) = anim.position();
        let m = (34. * u) as i32;
        Rect(x - m, y - m, x + (140. * u) as i32, y + 2 * m)
    } else {
        w.bounds()?
    };
    let target = visible.and_then(|a| a.target);
    if let Some(b) = target {
        r = Rect(
            r.0.min(b.0 - 6),
            r.1.min(b.1 - 6),
            r.2.max(b.2 + 6),
            r.3.max(b.3 + 6),
        );
    }
    if !marks.is_empty() {
        r = w.bounds()?;
    }
    let mut p = canvas(r.width(), r.height())?;
    let outline = |b: Rect| {
        rounded(
            (b.0 - r.0) as f32,
            (b.1 - r.1) as f32,
            b.width() as f32,
            b.height() as f32,
            8. * u,
        )
    };
    let mut avoid: Vec<_> = marks.iter().map(|(r, _)| *r).collect();
    for (b, text) in marks {
        paint(&mut p, &outline(*b), 0x38bdf8, 230, 2. * u);
        if !text.is_empty() {
            let spot = place_label(*b, ((260. * u) as i32, (24. * u) as i32), r, &avoid);
            avoid.push(spot);
            label(&mut p, (spot.0 - r.0, spot.1 - r.1), u, 0x38bdf8, text)?;
        }
    }
    if let Some(anim) = visible {
        let ((x, y), age) = anim.position();
        if age >= 0.
            && let Some(b) = target
        {
            paint(&mut p, &outline(b), 0x38bdf8, 180, 1.5 * u);
        }
        pointer(&mut p, (x - r.0, y - r.1), u, age, anim.typing, opts.badge)?;
    }
    layer.show(&p, (r.0, r.1), None, opacity)
}

fn run(rx: mpsc::Receiver<Command>, mut opts: Options, glow: Layer, ghost: Layer) {
    let mut window: Option<Window> = None;
    let mut glide: Option<Glide> = None;
    let mut marks = vec![];
    let start = Instant::now();
    let mut next = start;
    let mut fading: Option<Instant> = None;
    loop {
        let active = glide.as_ref().is_some_and(|g| g.position().1 < 0.5) || fading.is_some();
        let tick = if active {
            Duration::from_millis(16)
        } else {
            GLOW_INTERVAL
        };
        let event = if window.is_none() {
            match rx.recv() {
                Ok(c) => Some(c),
                Err(_) => break,
            }
        } else {
            match rx.recv_timeout(tick) {
                Ok(c) => Some(c),
                Err(mpsc::RecvTimeoutError::Timeout) => None,
                Err(_) => break,
            }
        };
        unsafe {
            let mut msg = MSG::default();
            while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                DispatchMessageW(&msg);
            }
        }
        match event {
            Some(Command::Pin(w)) => {
                if window != Some(w) {
                    glide = None;
                    marks.clear();
                }
                window = Some(w);
                fading = None;
            }
            Some(Command::Move(to, target, typing)) => {
                let from = glide.as_ref().map_or(to, |g| g.position().0);
                let distance = ((from.0 - to.0) as f32).hypot((from.1 - to.1) as f32);
                glide = Some(Glide {
                    start: Instant::now(),
                    from,
                    to,
                    duration: (distance / 2800.).clamp(0.11, 0.28),
                    target,
                    typing,
                });
            }
            Some(Command::Mark(b, s)) => marks.push((b, s)),
            Some(Command::Clear) => marks.clear(),
            Some(Command::Configure(o)) => opts = o,
            Some(Command::Done) => {
                fading = Some(Instant::now());
                glow.hide();
            }
            None => {}
        }
        let Some(w) = window else { continue };
        let alpha = fading.map_or(255, |t| {
            ((1. - t.elapsed().as_secs_f32() / 0.18) * 255.) as u8
        });
        if alpha == 0 || !w.exists() {
            ghost.hide();
            glow.hide();
            window = None;
            glide = None;
            marks.clear();
            fading = None;
            continue;
        }
        if !opts.glow || fading.is_some() {
            glow.hide();
        } else if Instant::now() >= next {
            if glow_frame(w, start.elapsed().as_secs_f32(), &glow).is_err() {
                glow.hide();
            }
            next = Instant::now() + GLOW_INTERVAL;
        }
        if render(&ghost, w, glide.as_ref(), &marks, opts, alpha).is_err() {
            ghost.hide();
        }
    }
}

#[test]
fn mirage_pixels() -> Result<()> {
    let mut p = canvas(200, 100)?;
    pointer(&mut p, (30, 30), 1., 1., false, false)?;
    let pixel = |x: usize, y: usize| p.pixels()[200 * y + x];
    assert!(pixel(34, 40).alpha() > 180);
    assert!(pixel(34, 40).blue() > pixel(34, 40).green());
    assert_eq!(pixel(18, 40).alpha(), 0);
    assert_eq!(MIRAGE[0], (0., 0.));
    assert!(GLOW_INTERVAL.as_millis() >= 250);
    Ok(())
}
fn overlap(a: Rect, b: Rect) -> i32 {
    (a.2.min(b.2) - a.0.max(b.0)).max(0) * (a.3.min(b.3) - a.1.max(b.1)).max(0)
}

pub fn place_label(target: Rect, (w, h): Point, screen: Rect, avoid: &[Rect]) -> Rect {
    let Rect(l, t, r, b) = target;
    let (cx, cy) = target.center();
    let mut best = (i32::MAX, i32::MAX);
    let mut result = screen;
    for d in [56, 112, 224] {
        let candidates = [
            (r + d, cy - h / 2),
            (l - d - w, cy - h / 2),
            (cx - w / 2, b + d),
            (cx - w / 2, t - d - h),
            (r + d, b + d),
            (l - d - w, b + d),
            (r + d, t - d - h),
            (l - d - w, t - d - h),
        ];
        for (i, (x, y)) in candidates.into_iter().enumerate() {
            let fx = x.max(screen.0 + 8).min(screen.2 - w - 8);
            let fy = y.max(screen.1 + 8).min(screen.3 - h - 8);
            let spot = Rect(fx, fy, fx + w, fy + h);
            let cost = (
                overlap(target, spot) + avoid.iter().map(|a| overlap(spot, *a)).sum::<i32>(),
                (fx - x).abs() + (fy - y).abs() + d + i as i32,
            );
            if cost < best {
                best = cost;
                result = spot;
            }
        }
        if best.0 == 0 {
            break;
        }
    }
    result
}

pub fn edge_point(r: Rect, p: Point) -> Point {
    let (x, y) = r.center();
    let (dx, dy) = ((p.0 - x) as f64, (p.1 - y) as f64);
    let scale = 1f64
        .min(r.width() as f64 / 2. / dx.abs())
        .min(r.height() as f64 / 2. / dy.abs());
    (
        x + (dx * scale).round() as i32,
        y + (dy * scale).round() as i32,
    )
}

#[test]
fn annotation_placement() {
    let screen = Rect(0, 0, 1920, 1040);
    for r in [
        Rect(0, 0, 40, 30),
        Rect(1880, 0, 1920, 30),
        Rect(0, 1000, 60, 1040),
        Rect(1850, 1000, 1920, 1040),
        Rect(900, 500, 960, 530),
        Rect(0, 0, 1920, 60),
    ] {
        let pos = place_label(r, (300, 80), screen, &[]);
        assert_eq!(overlap(pos, r), 0);
        assert_eq!(overlap(pos, screen), 300 * 80);
    }
    let boxes: Vec<_> = (0..5)
        .map(|i| Rect(100, 100 + 40 * i, 180, 130 + 40 * i))
        .collect();
    let mut taken = boxes.clone();
    for r in boxes {
        let pos = place_label(r, (200, 50), screen, &taken);
        assert!(taken.iter().all(|b| overlap(pos, *b) == 0));
        taken.push(pos);
    }
    assert_eq!(edge_point(Rect(100, 100, 200, 140), (400, 120)), (200, 120));
}
