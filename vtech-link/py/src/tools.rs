//! `main`, the `vtech-link` console script: the recovery tools (`vtech-link-recovery`'s command line).
//! The tools run with the GIL released; they take it back only to read a password with `getpass` and
//! to check for Ctrl-C.

use std::sync::atomic::{AtomicBool, Ordering};

use pyo3::prelude::*;

/// Run the tools with `sys.argv[1:]`; the exit status.
#[pyfunction]
pub fn main(py: Python<'_>) -> PyResult<i32> {
    let argv: Vec<String> = py.import("sys")?.getattr("argv")?.extract()?;
    // SIGTERM and SIGHUP (a closed SSH session) stop the tools like Ctrl-C, so `bridge` puts the
    // password back.
    let signal = py.import("signal")?;
    let interrupt = signal.getattr("default_int_handler")?;
    for name in ["SIGTERM", "SIGHUP"] {
        if let Ok(sig) = signal.getattr(name) {
            signal.getattr("signal")?.call1((sig, &interrupt))?;
        }
    }
    let args: Vec<String> = argv.into_iter().skip(1).collect();
    let interrupted = AtomicBool::new(false);
    let cancelled = || {
        if !interrupted.load(Ordering::Relaxed) && Python::attach(|py| py.check_signals().is_err()) {
            interrupted.store(true, Ordering::Relaxed);
        }
        interrupted.load(Ordering::Relaxed)
    };
    let prompt = |question: &str| -> Option<String> {
        Python::attach(|py| {
            py.import("getpass")
                .and_then(|m| m.getattr("getpass")?.call1((question,))?.extract::<String>())
                .ok()
        })
    };
    let code = py.detach(|| {
        let env = vtech_link_recovery::cli::StdEnv::new(Some(&cancelled));
        vtech_link_recovery::cli::run(&args, &env, &prompt)
    });
    // Drop a signal that came in after the last check, so it doesn't end in a traceback.
    let _ = py.check_signals();
    Ok(code)
}
