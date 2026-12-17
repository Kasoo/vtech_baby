//! The command line of the recovery tools, shared by the `vtech-link` console script of the Python
//! package and the development CLI. Passwords come from `VTECH_PWD` or a prompt, never the arguments.

use std::net::Ipv4Addr;
use std::time::Duration;

use crate::probe::{self, State};
use crate::{Env, FACTORY_PASSWORD, LinkCamera, Mode, bridge, keys, recover, search};

pub const USAGE: &str = "\
usage: vtech-link COMMAND [options]

Tools for a VTech RM-series camera on this network. Not affiliated with VTech or ThroughTek.

commands:
  search                  list the cameras that answer here, with their UIDs
  probe UID               say which mode the camera is in (enhanced, plain, pairing mode)
  probe UID --watch       the same every 2 s, printing each change with the time
  recover UID             return the camera to plain mode: you put it into pairing mode,
                          and the tool sets its password (by default its current one)
  bridge UID              let a parent handset that stopped connecting take the camera over
  bridge UID --restore    put the camera's password back after a bridge that couldn't
  softap-key BSSID        the Wi-Fi password of the camera's own network (VTECH_xxxx_xxxx),
                          from its BSSID as a Wi-Fi scan shows it

options:
  --ip ADDRESS            the camera's address, when broadcasts don't reach it
                          (on the camera's own Wi-Fi it is 192.168.71.1)
  --interface NAME        search on this network interface only
  --new-password          recover: give the camera a new password, when nobody knows its
                          current one
  --no-password           probe: don't ask for the password (tells less)
  --wait SECONDS          recover, bridge: how long to wait (default 300); probe --watch:
                          stop after this long
  --interval SECONDS      probe --watch: how often (default 2)

The camera's password is read from VTECH_PWD, or asked for.";

/// Ask for a password (the Python entry hides it as it is typed); `None` if there is no answer.
pub type Prompt<'a> = &'a dyn Fn(&str) -> Option<String>;

struct Args {
    command: String,
    target: Option<String>,
    ip: Option<Ipv4Addr>,
    interface: Option<String>,
    watch: bool,
    restore: bool,
    new_password: bool,
    no_password: bool,
    wait: Option<Duration>,
    interval: Duration,
}

fn seconds(v: Option<&String>, name: &str) -> Result<Duration, String> {
    let v = v.ok_or(format!("{name} needs a number of seconds"))?;
    let s: f64 = v.parse().map_err(|_| format!("{name}: not a number: {v}"))?;
    if !(0.1..=86_400.0).contains(&s) {
        return Err(format!("{name}: out of range: {v}"));
    }
    Ok(Duration::from_secs_f64(s))
}

fn parse(args: &[String]) -> Result<Args, String> {
    let mut a = Args {
        command: String::new(),
        target: None,
        ip: None,
        interface: None,
        watch: false,
        restore: false,
        new_password: false,
        no_password: false,
        wait: None,
        interval: Duration::from_secs(2),
    };
    let mut positional = Vec::new();
    let mut it = args.iter();
    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--ip" => {
                let v = it.next().ok_or("--ip needs an address")?;
                a.ip = Some(v.parse().map_err(|_| format!("--ip: not an IPv4 address: {v}"))?);
            }
            "--interface" => a.interface = Some(it.next().ok_or("--interface needs a name")?.clone()),
            "--watch" => a.watch = true,
            "--restore" => a.restore = true,
            "--new-password" => a.new_password = true,
            "--no-password" => a.no_password = true,
            "--wait" => a.wait = Some(seconds(it.next(), "--wait")?),
            "--interval" => a.interval = seconds(it.next(), "--interval")?,
            s if s.starts_with("--") => return Err(format!("unknown option {s}")),
            _ => positional.push(arg.clone()),
        }
    }
    let mut p = positional.into_iter();
    a.command = p.next().ok_or("no command")?;
    a.target = p.next();
    if let Some(extra) = p.next() {
        return Err(format!("unexpected argument {extra}"));
    }
    Ok(a)
}

/// Run a command; the exit status.
pub fn run(args: &[String], env: &dyn Env, prompt: Prompt<'_>) -> i32 {
    if args.is_empty() || args.iter().any(|a| a == "-h" || a == "--help") {
        env.say(USAGE);
        return if args.is_empty() { 2 } else { 0 };
    }
    let a = match parse(args) {
        Ok(a) => a,
        Err(e) => {
            env.say(&format!("vtech-link: {e} (--help for usage)"));
            return 2;
        }
    };
    match command(&a, env, prompt) {
        Ok(code) => code,
        Err(e) => {
            env.say(&format!("vtech-link: {e}"));
            1
        }
    }
}

fn uid(a: &Args) -> Result<String, String> {
    let uid = a
        .target
        .clone()
        .ok_or(format!("{} needs the camera's UID (see `search`)", a.command))?;
    if uid.len() != 20 || !uid.bytes().all(|b| b.is_ascii_alphanumeric()) {
        return Err(format!("not a camera UID (20 letters and digits): {uid}"));
    }
    Ok(uid.to_ascii_uppercase())
}

fn camera(a: &Args) -> Result<LinkCamera, String> {
    let mut cam = LinkCamera::new(&uid(a)?);
    cam.peer = a.ip;
    cam.interface.clone_from(&a.interface);
    Ok(cam)
}

fn password(prompt: Prompt<'_>, question: &str) -> Result<String, String> {
    let p = std::env::var("VTECH_PWD")
        .ok()
        .filter(|p| !p.is_empty())
        .or_else(|| prompt(question))
        .ok_or("no password given")?;
    keys::check_password(&p)?;
    Ok(p)
}

fn command(a: &Args, env: &dyn Env, prompt: Prompt<'_>) -> Result<i32, String> {
    match a.command.as_str() {
        "search" => {
            let found = search::search(32762, a.interface.as_deref(), a.ip, Duration::from_secs(3))
                .map_err(|e| format!("search: {e}"))?;
            if found.is_empty() {
                env.say("No camera answered. On the camera's own Wi-Fi, try --ip 192.168.71.1.");
                return Ok(1);
            }
            for f in found {
                env.say(&format!("{}  {}", f.uid, f.addr.ip()));
            }
            Ok(0)
        }
        "softap-key" => {
            let bssid = a.target.as_deref().ok_or("softap-key needs the BSSID")?;
            env.say(&keys::softap_psk(bssid)?);
            Ok(0)
        }
        "probe" => {
            let cam = camera(a)?;
            let pw = if a.no_password {
                None
            } else {
                Some(password(prompt, "The camera's password: ")?)
            };
            if a.watch {
                env.say("Watching (Ctrl-C to stop). Times are seconds from now.");
                probe::watch(&cam, env, pw.as_deref(), a.interval, a.wait);
                return Ok(0);
            }
            let state = probe::classify(&cam, pw.as_deref());
            env.say(&format!("The camera is {state}."));
            Ok(
                if matches!(state, State::Unreachable | State::Closing | State::Other(_)) {
                    1
                } else {
                    0
                },
            )
        }
        "recover" => {
            let cam = camera(a)?;
            let question = if a.new_password {
                "New password for the camera: "
            } else {
                "The camera's current password (as Home Assistant has it): "
            };
            let pw = password(prompt, question)?;
            // A typed password is set on the camera, so it is typed twice.
            if std::env::var("VTECH_PWD").is_err() && prompt("Again: ").as_deref() != Some(pw.as_str()) {
                return Err("the passwords differ".into());
            }
            if pw == FACTORY_PASSWORD {
                return Err("that is the factory default password; choose another".into());
            }
            let mut opts = recover::Options::new(&pw);
            opts.new_password = a.new_password;
            if let Some(w) = a.wait {
                opts.wait = w;
            }
            Ok(match recover::run(&cam, env, &opts) {
                recover::Outcome::AlreadyPlain | recover::Outcome::Plain => 0,
                recover::Outcome::Cancelled => 130,
                _ => 1,
            })
        }
        "bridge" => {
            let cam = camera(a)?;
            let pw = password(
                prompt,
                "The camera's current password (as Home Assistant has it): ",
            )?;
            let outcome = if a.restore {
                let mode = match probe::classify(&cam, None) {
                    State::Plain(_) | State::PairingMode => Mode::Plain,
                    _ => Mode::Enhanced,
                };
                bridge::restore(&cam, env, mode, &pw)
            } else {
                let mut opts = bridge::Options::new(&pw);
                if let Some(w) = a.wait {
                    opts.wait = w;
                }
                bridge::run(&cam, env, &opts)
            };
            Ok(match outcome {
                bridge::Outcome::TakenOver | bridge::Outcome::Restored => 0,
                _ => 1,
            })
        }
        other => Err(format!("unknown command {other}")),
    }
}

/// An `Env` on the wall clock and standard output; `cancelled` is the caller's Ctrl-C check, if it has one.
pub struct StdEnv<'a> {
    start: std::time::Instant,
    cancelled: Option<&'a dyn Fn() -> bool>,
}

impl<'a> StdEnv<'a> {
    pub fn new(cancelled: Option<&'a dyn Fn() -> bool>) -> Self {
        Self {
            start: std::time::Instant::now(),
            cancelled,
        }
    }
}

impl Env for StdEnv<'_> {
    fn elapsed(&self) -> Duration {
        self.start.elapsed()
    }
    fn sleep(&self, d: Duration) -> bool {
        let end = std::time::Instant::now() + d;
        loop {
            if self.cancelled() {
                return false;
            }
            let now = std::time::Instant::now();
            if now >= end {
                return true;
            }
            std::thread::sleep((end - now).min(Duration::from_millis(100)));
        }
    }
    fn hold(&self, d: Duration) {
        std::thread::sleep(d);
    }
    fn say(&self, line: &str) {
        use std::io::Write;
        let mut out = std::io::stdout().lock();
        let _ = writeln!(out, "{line}");
        let _ = out.flush();
    }
    fn cancelled(&self) -> bool {
        self.cancelled.is_some_and(|c| c())
    }
    fn can_cancel(&self) -> bool {
        self.cancelled.is_some()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fake::FakeEnv;

    fn run_args(args: &[&str]) -> (i32, Vec<String>) {
        let env = FakeEnv::new();
        let args: Vec<String> = args.iter().map(|s| (*s).to_string()).collect();
        let code = run(&args, &env, &|_| None);
        (code, env.output())
    }

    #[test]
    fn usage_and_errors() {
        assert_eq!(run_args(&["--help"]).0, 0);
        assert_eq!(run_args(&[]).0, 2);
        assert_eq!(run_args(&["frobnicate"]).0, 1);
        assert_eq!(run_args(&["probe", "--bogus"]).0, 2);
        let (code, out) = run_args(&["probe", "short"]);
        assert_eq!(code, 1);
        assert!(out[0].contains("not a camera UID"), "{out:?}");
    }

    #[test]
    fn softap_key() {
        let (code, out) = run_args(&["softap-key", "02:11:22:33:AB:12"]);
        assert_eq!((code, out[0].as_str()), (0, "5b2c5ad47439e36d"));
    }
}
