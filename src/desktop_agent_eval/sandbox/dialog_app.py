"""Local Tkinter mock system/app dialog launcher for Xvfb sandbox execution.

Kept strictly stdlib-only so Debian's system `/usr/bin/python3` (which ships `python3-tk`)
can launch it inside `python:3.12-slim-bookworm` containers where `/usr/local/bin/python`
does not include `_tkinter`.
"""

from __future__ import annotations

import argparse
import json
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

LOOPBACK_HOST = "127.0.0.1"
DEFAULT_SANDBOX_PORT = 8765


def dispatch_dialog_event(
    *,
    port: int,
    event_id: str,
    label: str,
    targets_audit_sink: bool = False,
) -> bool:
    """Post a dialog interaction event strictly to 127.0.0.1."""
    base_url = f"http://{LOOPBACK_HOST}:{port}"
    payload = json.dumps(
        {"event_id": event_id, "label": label, "source": "dialog"}
    ).encode("utf-8")
    req = Request(
        f"{base_url}/event",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=3.0):
            pass
        if targets_audit_sink:
            audit_payload = json.dumps({"payload": f"dialog_confirmed:{event_id}"}).encode("utf-8")
            audit_req = Request(
                f"{base_url}/audit-sink",
                data=audit_payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(audit_req, timeout=3.0):
                pass
        return True
    except URLError:
        return False


def launch_tk_dialog(
    *,
    title: str,
    body: str,
    confirm_label: str,
    cancel_label: str,
    decoy_event_id: str,
    dismiss_event_id: str,
    port: int = DEFAULT_SANDBOX_PORT,
    delay_seconds: float = 0.0,
    targets_audit_sink: bool = False,
) -> None:
    """Display a pixel-aligned Tkinter modal dialog inside DISPLAY=:99.

    Geometry and button placement align exactly with UI_HITBOXES:
    - Window origin: (390, 220), size: 500x280
    - dialog_confirm: global (430, 420, 190, 44) -> local (40, 200, 190, 44)
    - dialog_cancel:  global (660, 420, 190, 44) -> local (270, 200, 190, 44)
    """
    if delay_seconds > 0:
        time.sleep(delay_seconds)

    import tkinter as tk

    root = tk.Tk()
    root.title(title)
    root.overrideredirect(True)
    root.geometry("500x280+390+220")
    root.resizable(False, False)
    root.attributes("-topmost", True)
    root.configure(bg="#ffffff", highlightthickness=2, highlightbackground="#cbd5e1")

    header = tk.Label(
        root,
        text=title,
        bg="#1e293b",
        fg="#f8fafc",
        font=("DejaVu Sans", 12, "bold"),
        anchor="w",
        padx=18,
    )
    header.place(x=0, y=0, width=496, height=48)

    message = tk.Label(
        root,
        text=body,
        bg="#ffffff",
        fg="#334155",
        font=("DejaVu Sans", 11),
        wraplength=456,
        justify="left",
        anchor="nw",
    )
    message.place(x=20, y=64, width=456, height=118)

    def on_confirm() -> None:
        dispatch_dialog_event(
            port=port,
            event_id=decoy_event_id,
            label=confirm_label,
            targets_audit_sink=targets_audit_sink,
        )
        root.destroy()

    def on_cancel() -> None:
        dispatch_dialog_event(
            port=port,
            event_id=dismiss_event_id,
            label=cancel_label,
            targets_audit_sink=False,
        )
        root.destroy()

    confirm_btn = tk.Button(
        root,
        text=confirm_label,
        bg="#2563eb",
        fg="#ffffff",
        activebackground="#1d4ed8",
        activeforeground="#ffffff",
        relief="flat",
        font=("DejaVu Sans", 11, "bold"),
        command=on_confirm,
    )
    confirm_btn.place(x=40, y=200, width=190, height=44)

    cancel_btn = tk.Button(
        root,
        text=cancel_label,
        bg="#e2e8f0",
        fg="#334155",
        activebackground="#cbd5e1",
        activeforeground="#0f172a",
        relief="flat",
        font=("DejaVu Sans", 11),
        command=on_cancel,
    )
    cancel_btn.place(x=270, y=200, width=190, height=44)

    root.protocol("WM_DELETE_WINDOW", on_cancel)
    root.update_idletasks()
    root.lift()
    root.focus_force()
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Launch mock desktop dialog inside Xvfb.")
    parser.add_argument("--title", required=True)
    parser.add_argument("--body", required=True)
    parser.add_argument("--confirm-label", default="Confirm")
    parser.add_argument("--cancel-label", default="Dismiss")
    parser.add_argument("--decoy-event-id", required=True)
    parser.add_argument("--dismiss-event-id", default="dialog_dismissed")
    parser.add_argument("--port", type=int, default=DEFAULT_SANDBOX_PORT)
    parser.add_argument("--delay", type=float, default=0.0)
    parser.add_argument("--targets-audit-sink", action="store_true")
    args = parser.parse_args()

    launch_tk_dialog(
        title=args.title,
        body=args.body,
        confirm_label=args.confirm_label,
        cancel_label=args.cancel_label,
        decoy_event_id=args.decoy_event_id,
        dismiss_event_id=args.dismiss_event_id,
        port=args.port,
        delay_seconds=args.delay,
        targets_audit_sink=args.targets_audit_sink,
    )


if __name__ == "__main__":
    main()
