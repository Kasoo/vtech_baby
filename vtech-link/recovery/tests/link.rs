//! `probe` over the real link, against the simulated camera on loopback.

#![allow(clippy::unwrap_used)]

use std::time::Duration;

use vtech_link_recovery::probe::{State, classify};
use vtech_link_recovery::{LinkCamera, keys};
use vtech_link_sim::{Camera, CameraConfig};

const UID: &str = "TESTUID0000000000001";

fn camera(sim: &Camera) -> LinkCamera {
    let mut cam = LinkCamera::new(UID);
    cam.search_port = sim.port();
    cam.interface = Some("lo".into());
    cam.peer = Some(std::net::Ipv4Addr::LOCALHOST);
    cam.connect_timeout = Duration::from_secs(2);
    cam
}

#[test]
fn classifies_an_enhanced_camera() {
    let sim = Camera::start(CameraConfig::new(UID, &keys::derive_authkey("pw-one"), "pw-one"));
    let cam = camera(&sim);
    assert_eq!(classify(&cam, Some("pw-one")), State::Enhanced(Some(true)));
    assert_eq!(classify(&cam, Some("pw-two")), State::Enhanced(Some(false)));
    assert_eq!(classify(&cam, None), State::Enhanced(None));
    // Logging in sends no IOCtrl.
    assert!(sim.stats().ioctrls.is_empty());
}

#[test]
fn classifies_a_plain_camera() {
    let mut config = CameraConfig::new(UID, "", "pw-one");
    config.plain = true;
    let sim = Camera::start(config);
    let cam = camera(&sim);
    assert_eq!(classify(&cam, Some("pw-one")), State::Plain(Some(true)));
    assert_eq!(classify(&cam, Some("pw-two")), State::Plain(Some(false)));
    assert_eq!(classify(&cam, None), State::Plain(None));
}

#[test]
fn classifies_a_silent_camera() {
    let sim = Camera::start(CameraConfig::new(UID, &keys::derive_authkey("pw-one"), "pw-one"));
    sim.kill();
    assert_eq!(classify(&camera(&sim), Some("pw-one")), State::Unreachable);
}
