use std::process::Command;
use t4panel_agent::contract::is_agent_message;

#[test]
fn reports_capabilities() {
    let output = Command::new(env!("CARGO_BIN_EXE_t4panel-agent"))
        .arg("capabilities")
        .output()
        .unwrap();
    assert!(output.status.success());
    let message = serde_json::from_slice(&output.stdout).unwrap();
    assert!(is_agent_message(&message));
    assert_eq!(message["kind"], "capabilities");
}

#[test]
fn reports_machine_readable_build_identity() {
    let output = Command::new(env!("CARGO_BIN_EXE_t4panel-agent"))
        .arg("--build-info")
        .output()
        .unwrap();
    assert!(output.status.success());
    let info: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(info["name"], "t4panel-agent");
    assert_eq!(info["version"], env!("CARGO_PKG_VERSION"));
    assert_eq!(
        info["revision"],
        serde_json::json!(option_env!("T4PANEL_BUILD_REVISION"))
    );
    assert_eq!(
        info["target"],
        serde_json::json!(option_env!("T4PANEL_BUILD_TARGET"))
    );
}

#[test]
fn rejects_unknown_commands() {
    let output = Command::new(env!("CARGO_BIN_EXE_t4panel-agent"))
        .arg("workspace_write")
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty());
}
