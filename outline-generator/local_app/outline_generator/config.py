"""Settings from ~/OutlineGenerator/config.toml (design doc Section 9)."""
from __future__ import annotations

import os
import secrets
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_HOME = Path(os.environ.get("OG_HOME", Path.home() / "OutlineGenerator"))

DEFAULT_TOML = """# Application Outline Generator settings
# Model used for judgment calls and image reading (one line to change).
model = "claude-sonnet-5-5"
# Where finished Word outlines are saved.
output_folder = "~/Documents/Grant Outlines"
# File that holds the Anthropic API key (never put the key in the extension).
api_key_path = "~/OutlineGenerator/anthropic_api_key.txt"
# Port for the local app (listens on 127.0.0.1 only).
port = 8765
# Capturing organization and person (version 1 has one).
capturing_org_id = "org_001"
capturing_org_name = "FundingForge"
captured_by_user = "Diego"
"""


@dataclass
class Config:
    home: Path
    model: str
    output_folder: Path
    api_key_path: Path
    port: int
    capturing_org_id: str
    capturing_org_name: str
    captured_by_user: str
    token: str

    @property
    def db_path(self) -> Path:
        return self.home / "library.sqlite"

    @property
    def captures_dir(self) -> Path:
        return self.home / "captures"

    @property
    def snapshots_dir(self) -> Path:
        return self.home / "snapshots"

    @property
    def test_set_dir(self) -> Path:
        return self.home / "test_set"

    def api_key(self) -> str | None:
        if os.environ.get("ANTHROPIC_API_KEY"):
            return os.environ["ANTHROPIC_API_KEY"]
        if self.api_key_path.exists():
            k = self.api_key_path.read_text().strip()
            return k or None
        return None


def load(home: Path | None = None) -> Config:
    home = Path(home or DEFAULT_HOME).expanduser()
    home.mkdir(parents=True, exist_ok=True)
    for d in ("captures", "test_set", "logs", "snapshots"):
        (home / d).mkdir(exist_ok=True)
    cfg_file = home / "config.toml"
    if not cfg_file.exists():
        cfg_file.write_text(DEFAULT_TOML)
    data = tomllib.loads(cfg_file.read_text())
    tok_file = home / "pairing_token.txt"
    if not tok_file.exists():
        tok_file.write_text(secrets.token_hex(4).upper())
        tok_file.chmod(0o600)
    return Config(
        home=home,
        model=data.get("model", "claude-sonnet-5-5"),
        output_folder=Path(data.get("output_folder", "~/Documents/Grant Outlines")).expanduser(),
        api_key_path=Path(data.get("api_key_path", str(home / "anthropic_api_key.txt"))).expanduser(),
        port=int(data.get("port", 8765)),
        capturing_org_id=data.get("capturing_org_id", "org_001"),
        capturing_org_name=data.get("capturing_org_name", "FundingForge"),
        captured_by_user=data.get("captured_by_user", "Diego"),
        token=tok_file.read_text().strip(),
    )
