//! Find cameras by LAN search: the probe with no UID, which a camera answers with its UID. This is the
//! SDK's general LAN search (`IOTC_Lan_Search2_Ex`): no UID, no session token, no authKey.

use std::net::{Ipv4Addr, SocketAddr, SocketAddrV4, UdpSocket};
use std::time::{Duration, Instant};

use vtech_link_core::iotc::codec::{self, Ids, Inbound};
use vtech_link_core::runtime::egress;

/// How often the probe is repeated.
const RESEND: Duration = Duration::from_millis(500);

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Found {
    pub uid: String,
    pub addr: SocketAddrV4,
}

/// The sealed 88-byte probe with no UID.
fn probe() -> [u8; codec::PROBE_LEN] {
    let ids = Ids {
        uid: [0; 20],
        authkey: [0; 8],
        token: [0; 8],
        sdk_version: codec::SDK_VERSION,
    };
    let mut p = codec::probe(&ids);
    // The general search carries no session fields.
    if let Some(f) = p.get_mut(0x38..0x48) {
        f.fill(0);
    }
    codec::seal(&mut p);
    p
}

/// Broadcast on every attached subnet (or `interface`'s), and to `peer` if given, for `wait`; each
/// camera that answers, once.
pub fn search(
    port: u16,
    interface: Option<&str>,
    peer: Option<Ipv4Addr>,
    wait: Duration,
) -> std::io::Result<Vec<Found>> {
    let socket = UdpSocket::bind((Ipv4Addr::UNSPECIFIED, 0))?;
    socket.set_broadcast(true)?;
    socket.set_read_timeout(Some(Duration::from_millis(50)))?;
    let mut targets = egress::broadcast_targets(interface);
    targets.extend(peer);
    targets.retain(|t| egress::check(*t));
    let probe = probe();
    let start = Instant::now();
    let mut next = start;
    let mut found: Vec<Found> = Vec::new();
    let mut buf = [0u8; codec::MAX_DATAGRAM];
    while start.elapsed() < wait {
        if Instant::now() >= next {
            for t in &targets {
                let _ = socket.send_to(&probe, (*t, port));
            }
            next += RESEND;
        }
        let Ok((n, SocketAddr::V4(from))) = socket.recv_from(&mut buf) else {
            continue;
        };
        let Some(pkt) = buf.get_mut(..n) else { continue };
        if !matches!(codec::decode(pkt), Ok(Inbound::LanReply(_))) {
            continue;
        }
        // Both reply forms carry the UID at 0x10, NUL-padded.
        let Some(raw) = pkt.get(0x10..0x24) else { continue };
        let uid: String = raw
            .iter()
            .take_while(|b| **b != 0)
            .map(|b| char::from(*b))
            .collect();
        if !uid.is_empty() && !found.iter().any(|f| f.uid == uid) {
            found.push(Found { uid, addr: from });
        }
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::*;
    use vtech_link_sim::{Camera, CameraConfig};

    #[test]
    fn finds_the_simulated_camera() {
        let cam = Camera::start(CameraConfig::new("TESTUID0000000000001", "abcdefgh", "pw"));
        let found = search(
            cam.port(),
            None,
            Some(Ipv4Addr::LOCALHOST),
            Duration::from_millis(600),
        )
        .unwrap();
        assert_eq!(
            found,
            [Found {
                uid: "TESTUID0000000000001".into(),
                addr: cam.addr()
            }]
        );
        // The probe opened no session.
        assert_eq!(cam.stats().sessions, 0);
    }
}
