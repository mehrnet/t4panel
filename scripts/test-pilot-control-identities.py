#!/usr/bin/env python3
"""Keep the pilot PHP control socket aligned with the installed agent identity."""
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PILOT = ROOT / "deploy/pizza-pilot"
agent = (ROOT / "deploy/t4panel-agent.service").read_text()
socket = (PILOT / "t4panel-8863203143-php-control.socket").read_text()
bridge = (PILOT / "php-control.py").read_text()
acl = (PILOT / "t4panel-8863203143-php.service.d/agent-socket.conf").read_text()
lifecycle_socket = (ROOT / "deploy/t4panel-lifecycle.socket").read_text()
lifecycle_service = (ROOT / "deploy/t4panel-lifecycle@.service").read_text()
lifecycle_bridge = (ROOT / "deploy/t4panel-lifecycle-control.py").read_text()
lifecycle_tmpfiles = (ROOT / "deploy/t4panel-lifecycle.tmpfiles").read_text()

assert "Group=t4panel-agent" in agent
assert "SocketUser=root" in socket
assert "SocketGroup=t4panel-agent" in socket
assert "SocketMode=0660" in socket
assert "pwd.getpwnam('t4panel-agent').pw_uid" in bridge
assert "u:t4panel-agent:x" in acl
assert "u:t4panel-agent:rw" in acl
assert "SocketGroup=t4panel-agent" in lifecycle_socket
assert "SocketMode=0660" in lifecycle_socket
assert "Accept=yes" in lifecycle_socket
assert "StandardInput=socket" in lifecycle_service
assert "ProtectSystem=strict" in lifecycle_service
assert "d /run/t4panel-lifecycle 0750 root t4panel-agent -" in lifecycle_tmpfiles
assert "pwd.getpwnam(\"t4panel-agent\").pw_uid" in lifecycle_bridge
assert "StateDirectory=t4panel-lifecycle" in lifecycle_service
assert "/var/lib/t4panel-router" in lifecycle_service
assert "/run/t4panel-router-apply" not in lifecycle_service
for content in (socket, bridge, acl, lifecycle_socket, lifecycle_bridge):
    assert "t8panel-agent" not in content

print("pilot control socket, peer check, and FPM socket ACL use t4panel-agent")
