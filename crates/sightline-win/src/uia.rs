//! COM pointers never cross the worker boundary. A timeout must not cause a
//! second dispatch: the original UIA call could still complete.
use super::*;
use anyhow::{Context, bail};
use sightline_types::{Control, Scene};
use std::{
    collections::{HashMap, VecDeque},
    sync::mpsc,
    time::Duration,
};
use windows::{
    Win32::{
        System::{Com::*, Ole::*},
        UI::Accessibility::*,
    },
    core::{BSTR, HSTRING},
};

#[derive(Clone, Debug)]
pub enum Pattern {
    Invoke,
    Value(String),
    Range(f64),
    Read,
}

type Job = Box<dyn FnOnce(&mut Worker) + Send>;
pub struct Reader(mpsc::SyncSender<Job>);
impl Reader {
    pub fn start() -> Result<Self> {
        let (tx, rx) = mpsc::sync_channel::<Job>(1);
        std::thread::Builder::new()
            .name("Sightline UI Automation".into())
            .spawn(move || unsafe {
                if CoInitializeEx(None, COINIT_MULTITHREADED).is_err() {
                    return;
                }
                if let Ok(ui) =
                    CoCreateInstance::<_, IUIAutomation>(&CUIAutomation, None, CLSCTX_INPROC_SERVER)
                {
                    let mut worker = Worker {
                        ui,
                        cache: VecDeque::new(),
                        next: 1,
                    };
                    for job in rx {
                        job(&mut worker);
                    }
                }
                CoUninitialize();
            })?;
        Ok(Self(tx))
    }

    fn call<T: Send + 'static>(
        &self,
        f: impl FnOnce(&mut Worker) -> Result<T> + Send + 'static,
    ) -> Result<T> {
        let (tx, rx) = mpsc::channel();
        let expires = std::time::Instant::now() + Duration::from_secs(3);
        self.0
            .try_send(Box::new(move |worker| {
                // Drop jobs that waited in the queue longer than the deadline.
                if std::time::Instant::now() < expires {
                    let _ = tx.send(f(worker));
                }
            }))
            .map_err(|_| anyhow::anyhow!("UI Automation busy"))?;
        rx.recv_timeout(Duration::from_secs(3))
            .context("UI Automation timed out")?
    }
    pub fn scene(&self, w: Window) -> Result<Scene> {
        self.call(move |worker| worker.read(w))
    }
    pub fn apply(&self, w: Window, id: u32, pattern: Pattern) -> Result<Option<String>> {
        self.call(move |worker| {
            w.check()?;
            let e = worker
                .cache
                .iter()
                .find(|c| c.window == w)
                .and_then(|c| c.elements.get(&id))
                .context("stale control")?;
            apply(e, pattern)
        })
    }
}

struct Cache {
    window: Window,
    ids: HashMap<Vec<i32>, u32>,
    elements: HashMap<u32, IUIAutomationElement>,
}
struct Worker {
    ui: IUIAutomation,
    cache: VecDeque<Cache>,
    next: u32,
}
fn runtime(e: &IUIAutomationElement) -> Result<Vec<i32>> {
    unsafe {
        let array = e.GetRuntimeId()?;
        ensure!(!array.is_null(), "missing runtime id");
        let result = (|| -> Result<Vec<i32>> {
            let mut out = vec![];
            for i in SafeArrayGetLBound(array, 1)?..=SafeArrayGetUBound(array, 1)? {
                let mut n = 0i32;
                SafeArrayGetElement(array, &i, (&raw mut n).cast())?;
                out.push(n);
            }
            ensure!(!out.is_empty(), "empty runtime id");
            Ok(out)
        })();
        SafeArrayDestroy(array)?;
        result
    }
}
fn role(id: UIA_CONTROLTYPE_ID) -> &'static str {
    match id.0 {
        50000 => "button",
        50002 => "checkbox",
        50003 => "combobox",
        50004 => "edit",
        50005 => "link",
        50006 => "image",
        50007 => "listitem",
        50011 => "menuitem",
        50013 => "radio",
        50015 => "slider",
        50016 => "spinner",
        50019 => "tab",
        50020 => "text",
        50024 => "treeitem",
        50029 => "cell",
        50030 => "document",
        50034 => "header",
        _ => "custom",
    }
}
impl Worker {
    fn read(&mut self, w: Window) -> Result<Scene> {
        let mut scene = Scene {
            hwnd: w.id,
            title: w.title(),
            bounds: w.bounds()?,
            controls: vec![],
        };
        let mut cache = Cache {
            window: w,
            ids: HashMap::new(),
            elements: HashMap::new(),
        };
        let old = self.cache.iter().find(|c| c.window == w);
        unsafe {
            let root = self.ui.ElementFromHandle(w.check()?)?;
            let req = self.ui.CreateCacheRequest()?;
            for p in [
                UIA_ControlTypePropertyId,
                UIA_NamePropertyId,
                UIA_BoundingRectanglePropertyId,
                UIA_IsOffscreenPropertyId,
                UIA_IsEnabledPropertyId,
                UIA_HasKeyboardFocusPropertyId,
                UIA_AutomationIdPropertyId,
                UIA_RuntimeIdPropertyId,
                UIA_IsPasswordPropertyId,
                UIA_ValueValuePropertyId,
                UIA_ToggleToggleStatePropertyId,
                UIA_SelectionItemIsSelectedPropertyId,
                UIA_ExpandCollapseExpandCollapseStatePropertyId,
                UIA_RangeValueValuePropertyId,
            ] {
                req.AddProperty(p)?;
            }
            for pattern in [
                UIA_ValuePatternId,
                UIA_SelectionItemPatternId,
                UIA_RangeValuePatternId,
                UIA_TogglePatternId,
            ] {
                req.AddPattern(pattern)?;
            }
            let all = root.FindAllBuildCache(
                TreeScope_Descendants,
                &self.ui.CreateTrueCondition()?,
                &req,
            )?;
            for i in 0..all.Length()?.min(4000) {
                let Ok(e) = all.GetElement(i) else { continue };
                if e.CachedIsOffscreen().is_ok_and(|v| v.as_bool())
                    || !e.CachedIsEnabled().is_ok_and(|v| v.as_bool())
                {
                    continue;
                }
                let Ok(r) = e.CachedBoundingRectangle() else {
                    continue;
                };
                if r.right <= r.left || r.bottom <= r.top {
                    continue;
                }
                let rid = runtime(&e).ok();
                let id = rid
                    .as_ref()
                    .and_then(|r| old?.ids.get(r))
                    .copied()
                    .unwrap_or_else(|| {
                        let i = self.next;
                        self.next = self.next.wrapping_add(1);
                        i
                    });
                if let Some(key) = rid {
                    cache.ids.insert(key, id);
                }
                let password = e.CachedIsPassword().map_or(true, |v| v.as_bool());
                let value = if password {
                    String::new()
                } else {
                    e.GetCachedPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                        .and_then(|p| p.CachedValue())
                        .map(|s| s.to_string())
                        .or_else(|_| {
                            e.GetCachedPatternAs::<IUIAutomationRangeValuePattern>(
                                UIA_RangeValuePatternId,
                            )?
                            .CachedValue()
                            .map(|n| n.to_string())
                        })
                        .or_else(|_| {
                            e.GetCachedPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)?
                                .CachedToggleState()
                                .map(|s| if s == ToggleState_On { "on" } else { "off" }.to_owned())
                        })
                        .unwrap_or_default()
                };
                scene.controls.push(Control {
                    id,
                    role: role(e.CachedControlType().unwrap_or_default()).into(),
                    name: e.CachedName().unwrap_or_default().to_string(),
                    value,
                    bounds: Rect(r.left, r.top, r.right, r.bottom),
                    selected: e
                        .GetCachedPatternAs::<IUIAutomationSelectionItemPattern>(
                            UIA_SelectionItemPatternId,
                        )
                        .and_then(|p| p.CachedIsSelected())
                        .is_ok_and(|s| s.as_bool()),
                    focused: e.CachedHasKeyboardFocus().is_ok_and(|v| v.as_bool()),
                    password,
                    automation_id: e.CachedAutomationId().unwrap_or_default().to_string(),
                });
                cache.elements.insert(id, e);
            }
        }
        self.cache.retain(|c| c.window != w);
        self.cache.push_front(cache);
        self.cache.truncate(6);
        Ok(scene)
    }
}

fn apply(e: &IUIAutomationElement, action: Pattern) -> Result<Option<String>> {
    unsafe {
        ensure!(e.CurrentIsEnabled()?.as_bool(), "control disabled");
        match action {
            Pattern::Invoke => {
                if let Ok(p) =
                    e.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId)
                {
                    p.Invoke()?;
                } else if let Ok(p) =
                    e.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId)
                {
                    p.Toggle()?;
                } else if let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(
                    UIA_SelectionItemPatternId,
                ) {
                    p.Select()?;
                } else if let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(
                    UIA_ExpandCollapsePatternId,
                ) {
                    if p.CurrentExpandCollapseState()? == ExpandCollapseState_Expanded {
                        p.Collapse()?;
                    } else {
                        p.Expand()?;
                    }
                } else if let Ok(p) = e
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                        UIA_LegacyIAccessiblePatternId,
                    )
                {
                    p.DoDefaultAction()?;
                } else {
                    return Ok(None);
                }
            }
            Pattern::Range(fraction) => {
                let Ok(p) = e
                    .GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId)
                else {
                    return Ok(None);
                };
                let lo = p.CurrentMinimum()?;
                p.SetValue(lo + (p.CurrentMaximum()? - lo) * fraction.clamp(0., 1.))?;
            }
            Pattern::Value(ref text) => {
                if let Ok(p) =
                    e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                {
                    p.SetValue(&BSTR::from(text.as_str()))?;
                } else if let Ok(p) = e
                    .GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                        UIA_LegacyIAccessiblePatternId,
                    )
                {
                    p.SetValue(&HSTRING::from(text.as_str()))?;
                } else {
                    return Ok(None);
                }
            }
            Pattern::Read => {
                if e.CurrentIsPassword()?.as_bool() {
                    bail!("protected field")
                }
                if let Ok(p) =
                    e.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
                {
                    return Ok(Some(p.CurrentValue()?.to_string()));
                }
                if let Ok(p) = e.GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(
                    UIA_LegacyIAccessiblePatternId,
                ) {
                    return Ok(Some(p.CurrentValue()?.to_string()));
                }
                return Ok(None);
            }
        }
    }
    Ok(Some(String::new()))
}

#[test]
fn chrome_roles() {
    assert_eq!(role(UIA_TabItemControlTypeId), "tab");
    assert_eq!(role(UIA_EditControlTypeId), "edit");
    assert_eq!(role(UIA_SliderControlTypeId), "slider");
}
