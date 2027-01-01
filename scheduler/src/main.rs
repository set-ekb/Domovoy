// Host for upstream YaJarvis modules. No station firmware or network services.
use serde_json::{Value, json};
use std::{
    env, fs,
    io::{self, BufRead, BufReader, Read, Write},
    os::unix::net::UnixListener,
    path::PathBuf,
    process::Command,
    time::Duration,
};
use timers::{Kind, Timers};
#[path = "vendor/speech_parts.rs"]
mod speech_parts;
#[allow(dead_code)]
#[path = "vendor/stopwatch.rs"]
mod stopwatch;
#[allow(dead_code)]
#[path = "vendor/timers.rs"]
mod timers;

mod settings {
    use std::{
        fs::{File, OpenOptions},
        io::{self, Read, Write},
        os::unix::fs::OpenOptionsExt,
        path::Path,
    };
    pub fn rand_hex(n: usize) -> String {
        let mut b = vec![0; n];
        File::open("/dev/urandom")
            .and_then(|mut f| f.read_exact(&mut b))
            .expect("system entropy");
        b.iter().map(|v| format!("{v:02x}")).collect()
    }
    pub fn write_atomic(path: &Path, data: &[u8], mode: u32) -> io::Result<()> {
        let temp = path.with_file_name(format!(
            "{}.tmp",
            path.file_name().unwrap().to_string_lossy()
        ));
        let mut f = OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(mode)
            .open(&temp)?;
        let res = f
            .write_all(data)
            .and_then(|_| f.sync_all())
            .and_then(|_| std::fs::rename(&temp, path));
        if res.is_err() {
            let _ = std::fs::remove_file(&temp);
        }
        res
    }
}
mod fastcmd {
    pub fn canon_name(s: &str) -> String {
        s.to_lowercase()
            .replace('ё', "е")
            .split(|c: char| !c.is_alphanumeric())
            .filter(|s| !s.is_empty())
            .collect::<Vec<_>>()
            .join(" ")
    }
    pub fn command_for_phrase(s: &str, name: &str) -> String {
        let text = s.trim().to_lowercase();
        let prefix = text
            .split(|c: char| !c.is_alphanumeric())
            .next()
            .unwrap_or("");
        let rest = if prefix == name.to_lowercase()
            || matches!(prefix, "джарвис" | "jarvis" | "домовой")
        {
            &text[prefix.len()..]
        } else {
            &text
        };
        rest.trim_matches(|c: char| c.is_whitespace() || ",.!?".contains(c))
            .to_string()
    }
    #[cfg(test)]
    pub fn clarification(s: &str) -> Option<&'static str> {
        if s.split_whitespace().count() == 1 && matches!(s, "таймер" | "будильник") {
            Some("На какое время?")
        } else {
            None
        }
    }
}
mod bluetooth {
    // Only upstream's ringing alarm alias, never changes a Bluetooth device.
    pub fn parse_bt_command(s: &str) -> Option<bool> {
        (super::fastcmd::canon_name(s) == "выключи блютуз").then_some(false)
    }
}
mod led_midi {
    pub fn elapsed_digits(s: f64) -> (u8, u8) {
        let n = s as u64;
        if n >= 3600 {
            ((n / 3600).min(99) as u8, (n / 60 % 60) as u8)
        } else {
            ((n / 60) as u8, (n % 60) as u8)
        }
    }
}
#[cfg(test)]
fn timer_digits(s: f64) -> (u8, u8) {
    led_midi::elapsed_digits(s.ceil())
}
#[cfg(test)]
mod offline_voice {
    pub fn confirmed_action(s: &str) -> bool {
        s.starts_with("Запустил") || s.starts_with("Поставил")
    }
}

fn dispatch(t: &Timers, v: &Value, now: &jiff::Zoned) -> Result<Value, String> {
    let ts = now.timestamp().as_second();
    let id = v["id"].as_str().unwrap_or("");
    let op = v["op"].as_str().unwrap_or("");
    match op {
        "status" => {
            return Ok(json!({"items":t.list(),"watch":t.stopwatch.snapshot(),
            "ring":t.ringing_item(),"now":ts,"zone":now.time_zone().iana_name()}));
        }
        "restore_preview" | "restore_missing" => {
            return t.restore(&v["items"], now, op == "restore_missing");
        }
        "voice" => {
            let s = fastcmd::command_for_phrase(v["text"].as_str().unwrap_or(""), "Домовой");
            let reply = if let Some(action) = t.stopwatch.command(&s) {
                Some(t.stopwatch.apply(action))
            } else {
                t.handle_voice(&s, now)
            };
            return Ok(json!({"answer":reply}));
        }
        "pause" | "resume" | "restart" => {
            t.timer_action(id, op, ts)?;
        }
        "remove" => {
            if !t.remove(id)? {
                return Err("Событие уже удалено".into());
            }
        }
        "dismiss" => {
            t.dismiss();
        }
        "snooze" => {
            t.snooze(ts, 300)?;
        }
        _ => return Err("Неизвестная команда".into()),
    }
    Ok(json!({"ok":true}))
}
fn main() -> io::Result<()> {
    if env::args().nth(1).as_deref() == Some("--split-speech") {
        let mut text = String::new();
        io::stdin().take(16384).read_to_string(&mut text)?;
        println!("{}", json!(speech_parts::split(&text)));
        return Ok(());
    }
    let data =
        PathBuf::from(env::var_os("STATE_DIRECTORY").expect("STATE_DIRECTORY")).join("agenda.json");
    // Recover an incomplete write after an unclean exit; the last committed JSON wins.
    let pending = data.with_extension("json.tmp");
    if pending.is_file() {
        fs::rename(
            &pending,
            data.with_extension(format!("{}.partial", settings::rand_hex(6))),
        )?;
    }
    if data.try_exists()? {
        let _: Vec<timers::Item> = serde_json::from_slice(&fs::read(&data)?)?;
    }
    let t = Timers::open(&data);
    let path = PathBuf::from(env::var_os("RUNTIME_DIRECTORY").expect("RUNTIME_DIRECTORY"))
        .join("agenda.sock");
    if path.exists() {
        fs::remove_file(&path)?;
    }
    let socket = UnixListener::bind(path)?;
    let weak = std::sync::Arc::downgrade(&t);
    let silent = env::args().any(|s| s == "--silent-test");
    let zone = match env::var("DOMOVOY_TZ") {
        Ok(name) => jiff::tz::TimeZone::get(&name).map_err(io::Error::other)?,
        Err(_) => jiff::tz::TimeZone::system(),
    };
    let now = move || jiff::Timestamp::now().to_zoned(zone.clone());
    t.start(now.clone(), move |item| {
        let Some(store) = weak.upgrade() else { return };
        let title = match item.kind {
            Kind::Alarm => "Будильник",
            Kind::Timer => "Время вышло",
            Kind::Reminder => "Напоминание",
        };
        if !silent {
            let _ = Command::new("notify-send")
                .args(["-u", "critical", "-t", "20000", "--", title, &item.label])
                .status();
        }
        let cycles = if item.kind == Kind::Alarm { 12 } else { 1 };
        for _ in 0..cycles {
            if !store.is_ringing() {
                return;
            }
            if !silent {
                let gain = if item.kind == Kind::Alarm {
                    0.055 * item.effective_volume() as f32
                } else {
                    0.4
                };
                let _ = Command::new("pw-play")
                    .arg(format!("--volume={gain}"))
                    .arg("signal.wav")
                    .status();
            }
            for _ in 0..10 {
                if !store.is_ringing() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(100));
            }
        }
        if store.is_ringing() {
            store.dismiss();
        }
    });
    for stream in socket.incoming() {
        let Ok(mut conn) = stream else { continue };
        let timeout = Some(Duration::from_secs(2));
        conn.set_read_timeout(timeout)?;
        conn.set_write_timeout(timeout)?;
        let mut line = String::new();
        if BufReader::new((&conn).take(524_288))
            .read_line(&mut line)
            .is_err()
            || !line.ends_with('\n')
        {
            continue;
        }
        let result = serde_json::from_str(&line)
            .map_err(|e| e.to_string())
            .and_then(|v| dispatch(&t, &v, &now()));
        let _ = writeln!(conn, "{}", result.unwrap_or_else(|e| json!({"error":e})));
    }
    Ok(())
}
