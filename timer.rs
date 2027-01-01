use std::{fs, path::Path, process::Command, thread::sleep, time::{Duration,SystemTime,UNIX_EPOCH}};
fn main() -> std::io::Result<()> {
    let dir=std::env::var("STATE_DIRECTORY").expect("state directory");
    let once=std::env::args().any(|s|s=="--test");
    loop {
        let now=SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_millis() as u64;
        for entry in fs::read_dir(&dir)? {
            let path=entry?.path();
            if path.extension()!=Some("active".as_ref()) {continue}
            let Some(at)=path.file_stem().and_then(|s|s.to_str()).and_then(|s|s.split('-').next()).and_then(|s|s.parse::<u64>().ok()) else {continue};
            if at>now {continue}
            let done=path.with_extension("done");
            if fs::rename(&path,&done).is_err(){continue}
            if once {continue}
            let name=fs::read_to_string(&done).unwrap_or_default();
            let _=Command::new("notify-send").args(["-u","critical","--","Домовой • Время вышло",&name]).status();
            let _=Command::new("pw-play").args(["--volume=0.42","signal.wav"]).status();
        }
        if once {return Ok(())}
        sleep(Duration::from_millis(if fs::read_dir(Path::new(&dir))?.next().is_none(){500}else{200}));
    }
}
