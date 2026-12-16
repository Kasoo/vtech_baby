//! Route B: let a parent handset that no longer holds the camera's password take the camera over
//! (kit `09-enhanced-activation.md` §7). The camera's password is set to the factory default, which
//! every handset tries last; the handset logs in with it and sets a password of its own. If no handset
//! takes over in time, or on Ctrl-C, the camera's password is put back.

use std::time::Duration;

use crate::probe::{self, State};
use crate::{Camera, Env, FACTORY_PASSWORD, Mode, Refusal, refusal, secs, set_password};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    /// The handset set a password of its own.
    TakenOver,
    /// No handset took over; the camera has its password back.
    Restored,
    /// Nothing was changed, for this reason.
    NotStarted(String),
    /// The camera may still be on the factory default password.
    Stranded(String),
}

pub struct Options {
    /// The camera's current password.
    pub password: String,
    /// How long to wait for the handset.
    pub wait: Duration,
    pub poll: Duration,
}

impl Options {
    pub fn new(password: &str) -> Self {
        Self {
            password: password.to_string(),
            wait: Duration::from_secs(300),
            poll: Duration::from_secs(10),
        }
    }
}

pub fn run(cam: &dyn Camera, env: &dyn Env, opts: &Options) -> Outcome {
    if opts.password == FACTORY_PASSWORD {
        return not_started(
            env,
            "the camera is on the factory default password already".into(),
        );
    }
    let mode = match probe::classify(cam, Some(&opts.password)) {
        State::Enhanced(Some(true)) => Mode::Enhanced,
        State::Plain(Some(true)) => Mode::Plain,
        state => return not_started(env, format!("the camera is {state}; it must accept the password")),
    };
    if env.cancelled() {
        return not_started(env, "stopped".into());
    }
    let session = match cam.open(mode, &opts.password) {
        Ok(s) => s,
        Err(e) => return not_started(env, format!("connect failed: {e}")),
    };
    let result = set_password(session.as_ref(), &opts.password, FACTORY_PASSWORD);
    drop(session);
    match result {
        Ok(0) => {}
        Ok(n) => return not_started(env, format!("the camera refused the change (result {n})")),
        Err(e) => {
            env.say(&format!(
                "No reply to the password change ({e}); checking the camera..."
            ));
            if cam.open(mode, &opts.password).is_ok() {
                return not_started(env, "the camera kept its password".into());
            }
            if cam.open(mode, FACTORY_PASSWORD).is_err() {
                return Outcome::Stranded(stranded(env, "the camera accepts neither password"));
            }
        }
    }
    env.say("The camera is on the factory default password now. Power-cycle the parent handset, near the");
    env.say("camera: switch it off and on again. A handset that has hung only switches off when its power");
    env.say("button is held for about 30 s. A running handset may not try the factory default; one that");
    env.say("has just started does, and takes over within about a minute.");
    env.say(&format!(
        "Waiting up to {} for it to take over; the password is put back if it doesn't.",
        secs(opts.wait)
    ));
    if env.can_cancel() {
        env.say("Ctrl-C puts it back now.");
    } else {
        env.say("Don't stop this with Ctrl-C: it would leave the camera on the factory default (then run");
        env.say("`bridge --restore`).");
    }
    let deadline = env.elapsed() + opts.wait;
    let mut last: Option<Refusal> = None;
    loop {
        if !env.sleep(opts.poll) || env.elapsed() >= deadline {
            break;
        }
        match cam.open(mode, FACTORY_PASSWORD).map_err(|e| refusal(&e)) {
            Ok(_) => {
                if last.is_some() {
                    env.say(&format!(
                        "[{:6.1} s] Waiting for the handset.",
                        env.elapsed().as_secs_f64()
                    ));
                }
                last = None;
            }
            Err(r) if taken_over(mode, &r) => {
                env.say(&format!(
                    "[{:6.1} s] The handset has taken over: the camera has a password from the handset.",
                    env.elapsed().as_secs_f64()
                ));
                say_after_takeover(env);
                return Outcome::TakenOver;
            }
            Err(r) => {
                if last.as_ref() != Some(&r) {
                    let what = match &r {
                        Refusal::Unreachable => "The camera stopped answering. A handset that took over may have moved it to another Wi-Fi network.".to_string(),
                        Refusal::Silent => "Waiting for the handset.".to_string(),
                        Refusal::Closed => "The camera closed the connection (restarting?).".to_string(),
                        r => format!("camera: {r:?}"),
                    };
                    env.say(&format!("[{:6.1} s] {what}", env.elapsed().as_secs_f64()));
                }
                last = Some(r);
            }
        }
    }
    restore(cam, env, mode, &opts.password)
}

/// Put the password back: `old` is the factory default.
pub fn restore(cam: &dyn Camera, env: &dyn Env, mode: Mode, password: &str) -> Outcome {
    env.say("Putting the camera's password back...");
    for _ in 0..5 {
        match cam.open(mode, FACTORY_PASSWORD).map_err(|e| refusal(&e)) {
            Ok(session) => {
                let result = set_password(session.as_ref(), FACTORY_PASSWORD, password);
                drop(session);
                if cam.open(mode, password).is_ok() {
                    env.say("Done: the camera has its password back. No handset took over.");
                    return Outcome::Restored;
                }
                env.say(&format!(
                    "The camera doesn't accept its password after the change ({result:?}); retrying."
                ));
            }
            Err(r) if taken_over(mode, &r) => {
                if cam.open(mode, password).is_ok() {
                    env.say("The camera has its password back.");
                    return Outcome::Restored;
                }
                env.say("The handset has taken over after all.");
                say_after_takeover(env);
                return Outcome::TakenOver;
            }
            Err(_) => {}
        }
        // Not cancellable: leaving the camera on the factory default is the one outcome to avoid.
        env.hold(Duration::from_secs(3));
    }
    Outcome::Stranded(stranded(env, "the camera didn't answer"))
}

/// Whether a refused factory-default login means the camera has another password now: an enhanced camera
/// then refuses the authKey; a plain one, the login.
fn taken_over(mode: Mode, r: &Refusal) -> bool {
    matches!(
        (mode, r),
        (Mode::Enhanced, Refusal::WrongKey) | (Mode::Plain, Refusal::WrongPassword)
    )
}

fn say_after_takeover(env: &dyn Env) {
    env.say("The camera now has the handset's password: Home Assistant asks for new credentials. The");
    env.say("handset sends the password it holds, often one the camera had before it stopped connecting:");
    env.say("if you know that one, try it first (`vtech-link probe` with it, or type it in Home");
    env.say("Assistant's Reconfigure). Otherwise, on the handset: Menu, Connect mobile phone, and give");
    env.say(
        "Home Assistant that QR code. If the camera left your Wi-Fi, use Configure Wi-Fi on the handset.",
    );
}

fn not_started(env: &dyn Env, why: String) -> Outcome {
    env.say(&format!("Not started: {why}. Nothing was changed."));
    Outcome::NotStarted(why)
}

fn stranded(env: &dyn Env, why: &str) -> String {
    env.say(&format!(
        "Couldn't put the password back: {why}. The camera may still be on the factory"
    ));
    env.say("default password. Run `bridge --restore` once it answers.");
    why.to_string()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::fake::{Cam, FakeCamera, FakeEnv, Handset};

    /// A handset holding none of the camera's password, switched on at 30 s.
    fn stranded_handset() -> Handset {
        Handset {
            keys: vec!["H1".into(), "H0".into()],
            pending: None,
            on_from: Duration::from_secs(30),
        }
    }

    #[test]
    fn a_handset_takes_over() {
        let env = FakeEnv::new();
        let mut c = Cam::enhanced("K1");
        c.handset = Some(stranded_handset());
        let cam = FakeCamera::new(&env, c);
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::TakenOver);
        let c = cam.cam();
        assert!(c.enhanced);
        assert_eq!(c.password, "H1");
        assert_eq!(cam.requests(), [("K1".to_string(), FACTORY_PASSWORD.to_string())]);
    }

    #[test]
    fn no_handset_puts_the_password_back() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, Cam::enhanced("K1"));
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Restored);
        assert_eq!(cam.cam().password, "K1");
        assert_eq!(
            cam.requests(),
            [
                ("K1".to_string(), FACTORY_PASSWORD.to_string()),
                (FACTORY_PASSWORD.to_string(), "K1".to_string())
            ]
        );
    }

    #[test]
    fn ctrl_c_puts_the_password_back() {
        let env = FakeEnv::new();
        env.cancel_at.set(Some(Duration::from_secs(20)));
        let cam = FakeCamera::new(&env, Cam::plain("K1"));
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Restored);
        assert_eq!(cam.cam().password, "K1");
    }

    #[test]
    fn a_wrong_password_changes_nothing() {
        let env = FakeEnv::new();
        let cam = FakeCamera::new(&env, Cam::enhanced("K1"));
        assert!(matches!(
            run(&cam, &env, &Options::new("K2")),
            Outcome::NotStarted(_)
        ));
        assert!(cam.requests().is_empty());
    }

    #[test]
    fn a_silent_login_is_not_a_takeover() {
        let env = FakeEnv::new();
        let mut c = Cam::enhanced("K1");
        c.silent_logins = Some((Duration::from_secs(10), Duration::from_secs(40)));
        let cam = FakeCamera::new(&env, c);
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::Restored);
        assert_eq!(cam.cam().password, "K1");
    }

    #[test]
    fn works_on_a_plain_camera() {
        let env = FakeEnv::new();
        let mut c = Cam::plain("K1");
        c.handset = Some(stranded_handset());
        let cam = FakeCamera::new(&env, c);
        assert_eq!(run(&cam, &env, &Options::new("K1")), Outcome::TakenOver);
        assert!(!cam.cam().enhanced);
    }
}
