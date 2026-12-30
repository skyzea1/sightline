use super::*;
use slint::Color;
use windows::Win32::{
    Foundation::POINT,
    UI::{
        Input::KeyboardAndMouse::GetAsyncKeyState,
        WindowsAndMessaging::{GA_ROOT, GetAncestor, GetCursorPos, WindowFromPoint},
    },
};
#[derive(Default)]
pub struct Hover {
    open: Option<i32>,
    pin: bool,
    pending: Option<(Instant, Option<i32>)>,
    down: bool,
    esc: bool,
    over_panel: bool,
    target: Option<i32>,
}
fn metric(label: &str, value: &str, rgb: u32) -> Metric {
    Metric {
        label: label.into(),
        value: value.into(),
        tint: Color::from_argb_encoded(0xff000000 | rgb),
    }
}
fn compact(n: u64) -> String {
    match n {
        0..=999 => n.to_string(),
        1000..=999999 => format!("{:.1}k", n as f64 / 1000.),
        _ => format!("{:.1}m", n as f64 / 1e6),
    }
}
impl App {
    pub fn stats(&self) {
        let s = &self.chat.stats;
        let cache = s.tokens_cached.saturating_mul(100) / s.tokens_in.max(1);
        let pct = s.last_in.saturating_mul(100) / s.ctx_max.max(1);
        self.card
            .set_rate(format!("{}t {}s · {:.0} tok/s", s.turns, s.steps, s.tps()).into());
        self.card
            .set_tokens(format!("{} tok · {cache}%", compact(s.tokens_in + s.tokens_out)).into());
        self.card.set_context(format!("{pct}%").into());
    }
    pub fn dismiss(&mut self) {
        self.hover.open = None;
        self.hover.over_panel = false;
        self.hover.target = None;
        self.hover.pin = false;
        self.hover.pending = None;
        self.card.set_selected(-1);
        let _ = self.pop.hide();
    }
    pub fn popup_visible(&self) -> bool {
        self.hover.open.is_some()
    }
    pub fn hover(&mut self, id: i32, inside: bool) {
        if self.hover.pin {
            return;
        }
        if id >= 0 {
            if inside {
                self.hover.target = Some(id);
            } else if self.hover.target == Some(id) {
                self.hover.target = None;
            } else {
                return;
            }
        }
        if !inside && (self.hover.target.is_some() || self.hover.over_panel) {
            return;
        }
        if inside && id == -1 {
            self.hover.pending = None;
            return;
        }
        if inside && self.hover.open.is_some() {
            self.show_popup(id);
            return;
        }
        let delay = if inside { 135 } else { 200 };
        self.hover.pending = Some((
            Instant::now() + Duration::from_millis(delay),
            inside.then_some(id),
        ));
    }
    pub fn toggle(&mut self, id: i32) {
        if self.hover.pin && self.hover.open == Some(id) {
            self.dismiss();
        } else {
            self.show_popup(id);
            self.hover.pin = true;
        }
    }
    pub fn check_popup(&mut self) {
        if !self.visible || !self.opened {
            return;
        }
        // Track the popup HWND, including its children. A TouchArea over
        // Flickable would intercept pointer input intended for scrolling.
        unsafe {
            let down = GetAsyncKeyState(1) < 0 || GetAsyncKeyState(2) < 0;
            let esc = GetAsyncKeyState(27) < 0;
            if esc && !self.hover.esc && self.popup_visible() {
                self.dismiss();
            }
            if self.popup_visible() || (down && !self.hover.down) {
                let mut pt = POINT::default();
                if GetCursorPos(&mut pt).is_ok() {
                    let under = GetAncestor(WindowFromPoint(pt), GA_ROOT).0 as isize;
                    let over = self.popup_visible() && under == handle(self.pop.window());
                    if over != self.hover.over_panel {
                        self.hover.over_panel = over;
                        self.hover(-1, over);
                    }
                    if down && !self.hover.down && !over && under != handle(self.card.window()) {
                        self.dismiss();
                        if self.page != "Chat" && under != handle(self.bar.window()) {
                            self.hide_card();
                        }
                    }
                }
            }
            self.hover.down = down;
            self.hover.esc = esc;
        }
        if let Some((time, action)) = self.hover.pending
            && Instant::now() >= time
        {
            if let Some(id) = action {
                self.show_popup(id);
            } else {
                self.dismiss();
            }
        }
    }
    pub fn show_popup(&mut self, id: i32) {
        self.hover.pending = None;
        let s = &self.chat.stats;
        let pct = s.last_in * 100 / s.ctx_max.max(1);
        let denom = s.tokens_in.max(1) as f64;
        let tint = 0xd4d6dc;
        let (heading, rows) = match id {
            0 => (
                "Session statistics".to_owned(),
                vec![
                    metric("LLM time", &format!("{:.2} s", s.llm_ms / 1000.), tint),
                    metric(
                        "Avg time to first token (TTFT)",
                        &format!("{:.0} ms", s.ttft_sum / s.ttft_n.max(1) as f64),
                        tint,
                    ),
                    metric("Tokens per second (TPS)", &format!("{:.1}", s.tps()), tint),
                ],
            ),
            1 => (
                "Token usage".to_owned(),
                vec![
                    metric(
                        "Cache hit",
                        &format!("{:.1}%", s.tokens_cached as f64 * 100. / denom),
                        tint,
                    ),
                    metric(
                        "Uncached input",
                        &s.tokens_in.saturating_sub(s.tokens_cached).to_string(),
                        tint,
                    ),
                    metric("Cached input", &s.tokens_cached.to_string(), tint),
                    metric("Output", &s.tokens_out.to_string(), tint),
                ],
            ),
            2 => (
                format!(
                    "{pct}% of context used   ~{} / {}",
                    compact(s.last_in),
                    compact(s.ctx_max)
                ),
                vec![
                    metric("System prompt", &s.sys_tok.to_string(), 0x9ca3af),
                    metric("Screen & controls", &s.screen_tok.to_string(), 0xa78bfa),
                    metric("Chat & memory", &s.chat_tok.to_string(), 0x3b82f6),
                ],
            ),
            _ => {
                let Some(row) = self.rows.get((id - 3) as usize) else {
                    return;
                };
                let mut lines = row.info.lines();
                let title = lines.next().unwrap_or_default().to_string();
                (
                    title,
                    lines
                        .filter_map(|line| {
                            line.split_once(": ")
                                .map(|(key, v)| metric(key, v, 0x92c7f9))
                        })
                        .collect(),
                )
            }
        };
        self.hover.open = Some(id);
        self.card.set_selected(id);
        self.pop.set_title_text(heading.into());
        self.pop
            .set_items(std::rc::Rc::new(slint::VecModel::from(rows)).into());
        self.pop.set_segmented(id == 2);
        let cap = s.ctx_max.max(1) as f32;
        self.pop.set_system_ratio(s.sys_tok as f32 / cap);
        self.pop.set_screen_ratio(s.screen_tok as f32 / cap);
        self.pop.set_chat_ratio(s.chat_tok as f32 / cap);
        self.place_popup(id);
        let _ = self.pop.show();
        style(self.pop.window(), 12., true);
    }
    pub fn reposition_popup(&self) {
        if let Some(id) = self.hover.open {
            self.place_popup(id);
        }
    }
    fn place_popup(&self, id: i32) {
        let win = self.card.window();
        let pos = win.position();
        let sz = win.size();
        let scale = win.scale_factor();
        let (x, y) = popup(
            pos.x,
            pos.y,
            sz.width as i32,
            sz.height as i32,
            id,
            screen(pos.x, pos.y),
            scale,
        );
        self.pop
            .window()
            .set_position(slint::PhysicalPosition::new(x, y));
    }
}
