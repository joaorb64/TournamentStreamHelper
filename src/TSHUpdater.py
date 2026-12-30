"""Shows what changed since the installed version and updates to the latest release.

The new release is only downloaded here. scripts/launch.py installs it after the program
has closed, so no file is replaced while in use."""
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import requests
from loguru import logger
from qtpy.QtCore import *
from qtpy.QtGui import *
from qtpy.QtWidgets import *

from .Helpers.TSHDownloadHelper import DownloadDialog

REPO = "joaorb64/TournamentStreamHelper"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
# Not under tmp/, which the program deletes when it closes
UPDATE_DIR = Path("update_download")


def version_key(version):
    return tuple(int(n) for n in re.findall(r"\d+", str(version)))


def newer_releases(current):
    """The releases after `current`, newest first."""
    response = requests.get(f"https://api.github.com/repos/{REPO}/releases?per_page=30", timeout=15)
    response.raise_for_status()
    releases = [r for r in response.json()
                if not r.get("draft") and not r.get("prerelease")
                and version_key(r.get("tag_name")) > version_key(current)]
    return sorted(releases, key=lambda r: version_key(r.get("tag_name")), reverse=True)


def release_notes(releases):
    return "\n\n".join(f"# {r.get('tag_name')}\n\n{r.get('body') or ''}" for r in releases)


def can_self_update():
    """Only an installation started by TSH.bat / TSH.sh. A git checkout is updated with git."""
    return bool(os.environ.get("TSH_UV")) and not Path(".git").exists()


def download(release, parent):
    """Downloads the release and marks it to be installed. True if it is ready."""
    UPDATE_DIR.mkdir(parents=True, exist_ok=True)
    pending = UPDATE_DIR / "pending.json"
    pending.unlink(missing_ok=True)
    ready = []

    def validate(path):
        try:
            with zipfile.ZipFile(path) as archive:
                names = {n.split("/", 1)[-1] for n in archive.namelist()}
                if "scripts/launch.py" in names and archive.testzip() is None:
                    ready.append(True)
        except Exception:
            logger.opt(exception=True).error("The downloaded update is not a valid release")
        return bool(ready)

    zip_path = UPDATE_DIR / "release.zip"
    # GitHub sends no size for source zips: the progress bar needs one
    DownloadDialog(url=release["zipball_url"], filename=str(zip_path), desc=release["tag_name"],
                   assume_size=100 * 1024 * 1024,
                   validator=validate, parent=parent).exec()
    if not ready or not zip_path.exists():
        return False
    pending.write_text(json.dumps({"version": release["tag_name"]}), encoding="utf-8")
    return True


def restart_into_update():
    command = [os.environ["TSH_UV"], "run", "--no-project", str(Path("scripts") / "launch.py"),
               "--wait", str(os.getpid())]
    if sys.platform == "win32":
        subprocess.Popen(command, creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        subprocess.Popen(command, start_new_session=True)
    QCoreApplication.quit()


class UpdateDialog(QDialog):
    def __init__(self, current, releases, parent=None):
        super().__init__(parent)
        self.release = releases[0]
        self.setWindowTitle(QApplication.translate("app", "Updater"))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(640, 480)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            QApplication.translate("app", "New version available:") + f" {current} → {self.release['tag_name']}"))

        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(release_notes(releases))
        layout.addWidget(notes)

        if can_self_update():
            text = QApplication.translate(
                "app", "Updating restarts the program. Your settings and layouts are kept, and replaced files are saved in backup_before_update.")
        else:
            text = QApplication.translate(
                "app", "This installation can't update itself. Download the new version from the releases page.")
        label = QLabel(text)
        label.setWordWrap(True)
        layout.addWidget(label)

        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        buttons.addStretch(1)
        if can_self_update():
            update = QPushButton(QApplication.translate("app", "Update"))
            update.setDefault(True)
            update.clicked.connect(self.Update)
            buttons.addWidget(update)
        page = QPushButton(QApplication.translate("app", "Open releases page"))
        page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES_PAGE)))
        buttons.addWidget(page)
        cancel = QPushButton(QApplication.translate("app", "Cancel"))
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)

    def Update(self):
        if download(self.release, self):
            self.accept()
            restart_into_update()
        else:
            QMessageBox.warning(self, QApplication.translate("app", "Warning"),
                                QApplication.translate("app", "The update could not be downloaded."))
