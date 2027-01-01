//! Restore selected scheduled events under the scheduler's existing writer lock.
use super::{Item, Kind, Timers, next_reminder_repeat, next_repeat_fire};
use serde_json::{Value, json};
use std::collections::HashSet;

const MAX_EVENTS: usize = 256;
const YEAR: i64 = 366 * 86400;
const MAX_DATE: i64 = 253402300799; // End of year 9999, also safe for the panel.
const INVALID: &str = "Не удалось проверить расписание из архива.";

fn valid(item: &Item) -> bool {
    let timer = item.kind == Kind::Timer;
    let interval_ok = item.reminder_interval.as_ref().is_none_or(|r| {
        item.kind == Kind::Reminder
            && item.repeat_days.is_empty()
            && (60..=YEAR).contains(&r.seconds)
            && r.until_at.is_none_or(|end| (1..=MAX_DATE).contains(&end))
    });
    item.id.len() == 8
        && item.id.bytes().all(|b| b.is_ascii_hexdigit())
        && (1..=MAX_DATE).contains(&item.fire_at)
        && (0..=YEAR).contains(&item.duration_s)
        && (!timer || (item.duration_s > 0 && item.repeat_days.is_empty()))
        && item.label.len() <= 2048
        && !item.label.chars().any(char::is_control)
        && item.stream_url.is_empty()
        && item.fade_in_s <= super::MAX_ALARM_FADE_IN_S
        && (1..=super::MAX_ALARM_VOLUME).contains(&item.volume)
        && item.repeat_days.len() <= 7
        && item.repeat_days.iter().all(|d| *d <= 6)
        && item
            .paused_s
            .is_none_or(|n| timer && !item.enabled && (1..=YEAR).contains(&n))
        && item
            .snooze_at
            .is_none_or(|n| !timer && (1..=MAX_DATE).contains(&n))
        && interval_ok
}

fn upcoming(item: &mut Item, now: &jiff::Zoned) -> bool {
    let ts = now.timestamp().as_second();
    if item.paused_s.is_some() {
        return true;
    }
    item.snooze_at = item.snooze_at.filter(|at| *at > ts);
    if item.enabled && item.fire_at <= ts {
        let next = match item.kind {
            Kind::Alarm if !item.repeat_days.is_empty() => {
                next_repeat_fire(now, item.fire_at, &item.repeat_days)
            }
            Kind::Reminder => next_reminder_repeat(item, now),
            _ => None,
        };
        if let Some(at) = next {
            item.fire_at = at;
        } else {
            item.enabled = false;
        }
    }
    if let Some(r) = &item.reminder_interval
        && r.until_at.is_some_and(|end| item.fire_at > end)
    {
        return false;
    }
    item.active() && item.deadline() > ts
}

impl Timers {
    pub(crate) fn restore(
        &self,
        raw: &Value,
        now: &jiff::Zoned,
        write: bool,
    ) -> Result<Value, String> {
        let rows = raw.as_array().ok_or(INVALID)?;
        if rows.len() > MAX_EVENTS {
            return Err("В архиве больше 256 событий.".into());
        }
        let mut ids = HashSet::new();
        let mut candidates = vec![];
        for row in rows {
            // Item has permissive defaults for older databases. Never infer an
            // enabled event or its kind from missing archive fields.
            if !row["enabled"].is_boolean() || !row["kind"].is_string() {
                return Err(INVALID.into());
            }
            let mut item: Item = serde_json::from_value(row.clone()).map_err(|_| INVALID)?;
            if !valid(&item) || !ids.insert(item.id.clone()) {
                return Err(INVALID.into());
            }
            if upcoming(&mut item, now) {
                candidates.push(item);
            }
        }
        let mut st = self.st.lock().unwrap();
        let mut merged = st.items.clone();
        let mut selected = vec![];
        for item in candidates {
            if merged.iter().any(|old| {
                old.id == item.id
                    || (old.kind == item.kind
                        && old.label == item.label
                        && old.deadline() == item.deadline()
                        && old.paused_s == item.paused_s
                        && old.repeat_days == item.repeat_days
                        && old.reminder_interval == item.reminder_interval
                        && old.active() == item.active())
            }) {
                continue;
            }
            selected.push(item.clone());
            merged.push(item);
        }
        if write && !selected.is_empty() {
            self.commit(&mut st, merged)?;
        }
        drop(st);
        Ok(json!({"items":selected,"count":selected.len(),"skipped":rows.len()-selected.len()}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn time() -> jiff::Zoned {
        "2027-01-01T12:00:00+00:00[UTC]".parse().unwrap()
    }

    fn timer() -> Item {
        Item {
            id: "1234abcd".into(),
            fire_at: time().timestamp().as_second() + 300,
            duration_s: 300,
            ..Default::default()
        }
    }

    #[test]
    fn restore_recalculates_only_repeats() {
        let now = time();
        let mut item = timer();
        item.fire_at -= 3600;
        assert!(!upcoming(&mut item, &now));
        item.paused_s = Some(150);
        assert!(upcoming(&mut item, &now));
        item.paused_s = None;
        item.enabled = true;
        item.kind = Kind::Alarm;
        item.repeat_days = vec![1, 3];
        assert!(upcoming(&mut item, &now));
        assert!(item.fire_at > now.timestamp().as_second());
        item.kind = Kind::Reminder;
        item.repeat_days.clear();
        item.fire_at = now.timestamp().as_second() - 35;
        item.reminder_interval = Some(super::super::ReminderInterval {
            seconds: 60,
            until_at: None,
        });
        assert!(upcoming(&mut item, &now));
        assert_eq!(item.fire_at, now.timestamp().as_second() + 25);
    }

    #[test]
    fn restore_is_atomic_and_repeatable() {
        let dir =
            std::env::temp_dir().join(format!("domovoy-restore-{}", crate::settings::rand_hex(8)));
        std::fs::create_dir(&dir).unwrap();
        let path = dir.join("agenda.json");
        let t = Timers::open(&path);
        let batch = json!([timer()]);
        assert_eq!(t.restore(&batch, &time(), false).unwrap()["count"], 1);
        assert!(!path.exists());
        let mut bad = timer();
        bad.id = "deadbeef".into();
        bad.stream_url = "https://example.invalid".into();
        assert!(t.restore(&json!([timer(), bad]), &time(), true).is_err());
        assert!(t.list().is_empty());
        assert!(
            t.restore(&json!([timer(), timer()]), &time(), true)
                .is_err()
        );
        assert!(
            t.restore(&json!([{"id":"1234abcd"}]), &time(), true)
                .is_err()
        );
        let pending = dir.join("agenda.json.tmp");
        std::fs::write(&pending, b"busy").unwrap();
        assert!(t.restore(&batch, &time(), true).is_err());
        assert!(t.list().is_empty());
        std::fs::remove_file(pending).unwrap();
        assert_eq!(t.restore(&batch, &time(), true).unwrap()["count"], 1);
        assert_eq!(t.restore(&batch, &time(), true).unwrap()["count"], 0);
        assert_eq!(Timers::open(&path).list(), vec![timer()]);
        std::fs::remove_dir_all(dir).unwrap();
    }
}
