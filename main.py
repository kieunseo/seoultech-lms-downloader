import sys
import re
import time
import unicodedata
import os
from pathlib import Path
from urllib.parse import urlparse

from PyQt5.QtCore import QProcess, Qt
from PyQt5.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QLabel,
    QPushButton, QFileDialog, QPlainTextEdit, QMessageBox, QCheckBox,
    QStyleFactory, QTableWidget, QTableWidgetItem, QHeaderView, QProgressBar,
    QGroupBox, QGridLayout, QSplitter, QFrame
)
from PyQt5.QtGui import QFont

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    NoSuchElementException, UnexpectedAlertPresentException,
    NoAlertPresentException, TimeoutException
)
import platform
from datetime import datetime


LMS_LOGIN = "https://eclass.seoultech.ac.kr/ilos/main/member/login_form.acl"


# -------- theme --------

def apply_theme(app: QApplication):
    app.setStyle(QStyleFactory.create("Fusion"))
    pal = app.palette()
    pal.setColor(pal.Window,          Qt.black)
    pal.setColor(pal.WindowText,      Qt.white)
    pal.setColor(pal.Base,            Qt.black)
    pal.setColor(pal.AlternateBase,   Qt.black)
    pal.setColor(pal.ToolTipBase,     Qt.white)
    pal.setColor(pal.ToolTipText,     Qt.black)
    pal.setColor(pal.Text,            Qt.white)
    pal.setColor(pal.Button,          Qt.black)
    pal.setColor(pal.ButtonText,      Qt.white)
    pal.setColor(pal.Highlight,       Qt.darkGray)
    pal.setColor(pal.HighlightedText, Qt.white)
    app.setPalette(pal)
    app.setFont(QFont("Apple SD Gothic Neo" if sys.platform == "darwin" else "Segoe UI", 11))
    app.setStyleSheet("""
    QWidget { font-size: 11pt; }
    QGroupBox {
        font-weight: 600; border: 1px solid #3a3a3a; border-radius: 8px;
        margin-top: 16px; padding: 12px;
    }
    QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; }
    QLineEdit, QPlainTextEdit {
        border: 1px solid #4a4a4a; border-radius: 6px; padding: 8px;
        background: #101010; selection-background-color: #3a3a3a;
    }
    QPushButton {
        border: 1px solid #5a5a5a; border-radius: 8px;
        padding: 8px 14px; background: #1a1a1a;
    }
    QPushButton:hover { background: #222; }
    QPushButton:pressed { background: #111; }
    QPushButton:disabled { color: #555; border-color: #333; }
    QPushButton[primary="true"] {
        background: #2d6cdf; border-color: #2d6cdf; color: white; font-weight: 600;
    }
    QPushButton[accent="true"] {
        background: #1a7a3a; border-color: #1a7a3a; color: white; font-weight: 600;
    }
    QTableWidget { border: 1px solid #3a3a3a; border-radius: 8px; gridline-color: #2a2a2a; }
    QHeaderView::section { background: #1a1a1a; border: none; padding: 6px; }
    QProgressBar { border: 1px solid #3a3a3a; border-radius: 6px; text-align: center; }
    QProgressBar::chunk { background: #2d6cdf; border-radius: 6px; }
    QLabel#guide { color: #aaa; font-size: 10pt; }
    """)


# -------- utils --------

def open_folder(path: str):
    if platform.system() == "Windows":
        os.startfile(path)
    elif platform.system() == "Darwin":
        os.system(f"open '{path}'")
    else:
        os.system(f"xdg-open '{path}'")


def sanitize_filename(name: str, max_len: int = 150) -> str:
    name = unicodedata.normalize("NFKC", name or "").strip()
    forbidden = '<>:"/\\|?*\0'
    name = "".join("" if ch in forbidden else ch for ch in name)
    name = re.sub(r'\s+', ' ', name).strip()
    name = "".join(ch if ch.isprintable() else " " for ch in name).strip()
    return (name or "untitled")[:max_len].rstrip()


def build_cookie_header(driver, target_url: str) -> str:
    try:
        cookies = driver.get_cookies()
    except Exception:
        return ""
    t_host = urlparse(target_url).netloc
    pairs = []
    for c in cookies:
        name = c.get("name")
        value = c.get("value")
        domain = (c.get("domain") or "").lstrip(".")
        if name and value and (t_host.endswith(domain) or domain.endswith(t_host)):
            pairs.append(f"{name}={value}")
    return "; ".join(pairs)


# -------- video URL extraction (m3u8 or direct mp4) --------

VIDEO_RE = re.compile(r'https?://[^\s"\'<>]+?\.(?:m3u8|mp4)(?:[^\s"\'<>]*)?')


def is_video_url(url: str) -> bool:
    return bool(url) and (".m3u8" in url or url.lower().endswith(".mp4"))


def find_video_in_html(html: str) -> str:
    m = VIDEO_RE.search(html)
    return m.group(0) if m else ""


def _scan_frame(driver) -> str:
    """Scan the current frame for a video URL."""
    # <video src> or <video><source src>
    for sel in ("video[src]", "video source[src]"):
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            src = el.get_attribute("src") or ""
            if is_video_url(src):
                return src
        except Exception:
            pass
    # page source regex
    return find_video_in_html(driver.page_source or "")


def extract_video_url_from_driver(driver) -> str:
    """Try multiple strategies: direct elements → page source → iframes (2 deep)."""
    found = _scan_frame(driver)
    if found:
        return found

    try:
        iframes = driver.find_elements(By.TAG_NAME, "iframe")
    except Exception:
        iframes = []

    for iframe in iframes:
        try:
            driver.switch_to.frame(iframe)
        except Exception:
            continue
        found = _scan_frame(driver)
        if found:
            driver.switch_to.default_content()
            return found
        # one level deeper
        try:
            for nf in driver.find_elements(By.TAG_NAME, "iframe"):
                try:
                    driver.switch_to.frame(nf)
                    found = _scan_frame(driver)
                    if found:
                        driver.switch_to.default_content()
                        return found
                except Exception:
                    pass
                finally:
                    try:
                        driver.switch_to.parent_frame()
                    except Exception:
                        pass
        except Exception:
            pass
        driver.switch_to.default_content()

    return ""


def extract_title(driver) -> str:
    selectors = [
        "#content_title", ".content_title", ".title_strong",
        ".vod-title", "h1.vod-title", ".lecture_title", ".lecture-title",
        ".board-tit", ".course-title", "h2.page-title", ".cls-title",
        "#subject_title", ".online_title", ".sec-title", "h2", "h1",
    ]
    for sel in selectors:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            text = (el.text or "").strip()
            if text and len(text) > 1:
                return text
        except Exception:
            pass
    try:
        title = driver.title.strip()
        for sep in [" - ", " | ", " :: "]:
            if sep in title:
                title = title.split(sep)[0].strip()
        return title
    except Exception:
        return ""


# -------- Main GUI --------

class SeoulTechDownloader(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("서울과기대 eclass 강의 다운로더")
        self.setMinimumWidth(980)

        self.proc = None
        self.driver = None
        self.pending_jobs = []   # (page_url, m3u8, title, out_file)
        self.current_job = None

        # --- Output folder ---
        self.out_dir_edit = QLineEdit(str(Path.home() / "Documents" / "강의"))
        btn_dir = QPushButton("저장 폴더...")
        btn_dir.clicked.connect(self.choose_out_dir)

        # --- Options ---
        self.chk_copy = QCheckBox("재인코딩 없이 저장 (-c copy)")
        self.chk_copy.setChecked(True)
        self.chk_mp3 = QCheckBox("MP3로 추출")
        self.chk_mp3.setChecked(False)

        # --- Buttons ---
        self.btn_login   = QPushButton("① 로그인 (브라우저 열기)")
        self.btn_extract = QPushButton("② 현재 페이지에서 추출")
        self.btn_dl      = QPushButton("③ 대기열 다운로드 시작")
        self.btn_stop    = QPushButton("현재 항목 중지")
        self.btn_clear   = QPushButton("대기열 비우기")
        self.btn_close   = QPushButton("브라우저 닫기")

        self.btn_extract.setEnabled(False)
        self.btn_dl.setEnabled(False)
        self.btn_stop.setEnabled(False)

        self.btn_login.clicked.connect(self.start_login)
        self.btn_extract.clicked.connect(self.extract_current_page)
        self.btn_dl.clicked.connect(self.start_download)
        self.btn_stop.clicked.connect(self.stop_current)
        self.btn_clear.clicked.connect(self.clear_queue)
        self.btn_close.clicked.connect(self.close_browser)

        # --- Log ---
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)

        # ========= Layout =========
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # Guide box
        box_guide = QGroupBox("사용 방법")
        guide_layout = QVBoxLayout()
        guide_text = QLabel(
            "① 로그인 버튼 → 열린 Chrome에서 eclass 로그인\n"
            "② eclass에서 강의 영상 페이지로 직접 이동 (클릭)\n"
            "③ 이 앱에서 '현재 페이지에서 추출' 클릭 → 대기열에 추가됨\n"
            "④ 여러 강의 반복 후 '대기열 다운로드 시작' 클릭"
        )
        guide_text.setObjectName("guide")
        guide_layout.addWidget(guide_text)
        box_guide.setLayout(guide_layout)
        root.addWidget(box_guide)

        # Toolbar
        toolbar = QHBoxLayout()
        for btn, prop in [
            (self.btn_login,   None),
            (self.btn_extract, "accent"),
            (self.btn_dl,      "primary"),
            (self.btn_stop,    None),
            (self.btn_clear,   None),
            (self.btn_close,   None),
        ]:
            if prop:
                btn.setProperty(prop, "true")
            toolbar.addWidget(btn)
        toolbar.addStretch(1)
        root.addLayout(toolbar)

        # Output + options
        box_cfg = QGroupBox("저장 설정")
        g = QGridLayout()
        g.setSpacing(8)
        g.addWidget(QLabel("저장 폴더"), 0, 0)
        g.addWidget(self.out_dir_edit, 0, 1)
        g.addWidget(btn_dir, 0, 2)
        row_chk = QHBoxLayout()
        row_chk.addWidget(self.chk_copy)
        row_chk.addWidget(self.chk_mp3)
        row_chk.addStretch(1)
        g.addLayout(row_chk, 1, 0, 1, 3)
        box_cfg.setLayout(g)
        root.addWidget(box_cfg)

        # Queue table + log splitter
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)

        self.tbl = QTableWidget(0, 4, self)
        self.tbl.setHorizontalHeaderLabels(["제목", "상태", "영상 URL", "출력 파일"])
        hdr = self.tbl.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setSelectionBehavior(self.tbl.SelectRows)
        self.tbl.setEditTriggers(self.tbl.NoEditTriggers)

        log_box = QGroupBox("로그")
        vlog = QVBoxLayout(log_box)
        vlog.addWidget(self.log)

        split.addWidget(self.tbl)
        split.addWidget(log_box)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        root.addWidget(split, 1)

        # Status bar
        status_row = QHBoxLayout()
        self.lbl_status = QLabel("대기 중")
        self.progress = QProgressBar()
        self.progress.setMinimum(0)
        self.progress.setMaximum(100)
        self.progress.setValue(0)
        status_row.addWidget(self.lbl_status)
        status_row.addStretch(1)
        status_row.addWidget(self.progress)
        root.addLayout(status_row)

    # -------- helpers --------

    def log_msg(self, text: str):
        ts = datetime.now().strftime("[%H:%M:%S] ")
        text = text.rstrip("\n")
        lines = text.split("\n")
        stamped = "\n".join(
            [(ts + lines[0])] + [(" " * len(ts) + L) for L in lines[1:]]
        ) + "\n"
        self.log.moveCursor(self.log.textCursor().End)
        self.log.insertPlainText(stamped)
        self.log.moveCursor(self.log.textCursor().End)

    def _dismiss_alert(self):
        try:
            time.sleep(0.4)
            alert = self.driver.switch_to.alert
            self.log_msg(f"[INFO] 알림: '{alert.text}' → 확인")
            alert.accept()
        except Exception:
            pass

    def _recover_window(self) -> bool:
        try:
            _ = self.driver.title
            return True
        except Exception:
            pass
        try:
            handles = self.driver.window_handles
            if handles:
                self.driver.switch_to.window(handles[-1])
                return True
        except Exception:
            pass
        return False

    def _row_for_current(self) -> int:
        if not self.current_job:
            return -1
        _, _, title, out_file = self.current_job
        for r in range(self.tbl.rowCount()):
            if (self.tbl.item(r, 0).text() == title
                    and self.tbl.item(r, 3).text() == out_file):
                return r
        return -1

    # -------- login --------

    def start_login(self):
        if self.driver:
            try:
                if self._recover_window():
                    self.log_msg("[INFO] 브라우저가 이미 열려 있습니다.")
                    self.btn_extract.setEnabled(True)
                    return
            except Exception:
                pass
            self.driver = None

        self.log_msg(f"[INFO] Chrome 시작 → {LMS_LOGIN}")
        opts = Options()
        self.driver = webdriver.Chrome(options=opts)
        self.driver.get(LMS_LOGIN)
        self.btn_extract.setEnabled(True)
        self.log_msg("[OK] 브라우저가 열렸습니다.\n"
                     "    eclass에 로그인한 뒤 강의 영상 페이지로 이동하세요.\n"
                     "    영상이 재생되는 페이지에서 '② 현재 페이지에서 추출'을 누르세요.")

    def close_browser(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            self.driver = None
            self.btn_extract.setEnabled(False)
            self.btn_dl.setEnabled(False)
            self.log_msg("[INFO] 브라우저 종료.")

    # -------- extract from current page --------

    def extract_current_page(self):
        if not self.driver:
            QMessageBox.warning(self, "브라우저 없음", "'① 로그인' 버튼으로 브라우저를 먼저 여세요.")
            return

        if not self._recover_window():
            QMessageBox.warning(self, "창 없음", "브라우저 창이 닫혔습니다. 다시 로그인하세요.")
            return

        try:
            page_url = self.driver.current_url
        except Exception:
            page_url = "(알 수 없음)"

        self.log_msg(f"[INFO] 현재 페이지 추출 중: {page_url}")

        # Wait briefly for any ongoing page load
        try:
            WebDriverWait(self.driver, 10).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
        except Exception:
            pass

        self._dismiss_alert()
        time.sleep(1)

        title = extract_title(self.driver)
        video_url = extract_video_url_from_driver(self.driver)

        if not video_url:
            self.log_msg("[INFO] 플레이어 초기화 대기 중... (최대 10초)")
            for _ in range(5):
                time.sleep(2)
                video_url = extract_video_url_from_driver(self.driver)
                if video_url:
                    break

        if not video_url:
            try:
                html = self.driver.page_source or ""
                if "A-210" in html or "존재하지 않는 활동" in html or "삭제되" in html:
                    QMessageBox.warning(
                        self, "eclass 오류 (A-210)",
                        "강의 페이지를 찾을 수 없습니다.\n\n"
                        "eclass 브라우저에서 강의 목록 → 영상 재생 화면까지\n"
                        "직접 클릭해서 이동한 뒤 이 버튼을 누르세요."
                    )
                    return
            except Exception:
                pass
            QMessageBox.warning(
                self, "추출 실패",
                "영상 URL을 찾지 못했습니다.\n\n"
                "• 영상이 완전히 로드된 뒤 다시 시도하세요.\n"
                "• 재생 버튼을 눌러 영상을 시작한 뒤 다시 시도하세요."
            )
            return

        if not title:
            title = f"lecture_{int(time.time())}"

        # Build output path
        out_dir = Path(self.out_dir_edit.text().strip() or ".").resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        ext = ".mp3" if self.chk_mp3.isChecked() else ".mp4"
        base = sanitize_filename(title)
        candidate = base
        n = 1
        existing_files = {self.tbl.item(r, 3).text() for r in range(self.tbl.rowCount())}
        while True:
            out_path = out_dir / f"{candidate}{ext}"
            if not out_path.exists() and str(out_path) not in existing_files:
                break
            n += 1
            candidate = f"{base} ({n})"
        out_file = str(out_dir / f"{candidate}{ext}")

        self.pending_jobs.append((page_url, video_url, title, out_file))

        row = self.tbl.rowCount()
        self.tbl.insertRow(row)
        self.tbl.setItem(row, 0, QTableWidgetItem(title))
        self.tbl.setItem(row, 1, QTableWidgetItem("대기"))
        self.tbl.setItem(row, 2, QTableWidgetItem(video_url))
        self.tbl.setItem(row, 3, QTableWidgetItem(out_file))

        self.btn_dl.setEnabled(True)
        self.log_msg(
            f"[OK] 대기열 추가!\n"
            f"     제목: {title}\n"
            f"     URL:  {video_url}\n"
            f"     저장: {out_file}\n"
            f"[INFO] 다음 강의 페이지로 이동 후 다시 '② 현재 페이지에서 추출'을 누르거나,\n"
            f"       '③ 대기열 다운로드 시작'을 눌러 다운로드를 시작하세요."
        )

    def clear_queue(self):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            QMessageBox.warning(self, "다운로드 중", "다운로드 중에는 대기열을 비울 수 없습니다.")
            return
        self.pending_jobs.clear()
        self.tbl.setRowCount(0)
        self.btn_dl.setEnabled(False)
        self.log_msg("[INFO] 대기열을 비웠습니다.")

    # -------- download --------

    def start_download(self):
        if not self.pending_jobs:
            QMessageBox.information(self, "대기열 없음", "추출된 항목이 없습니다.")
            return
        if not self._ffmpeg_ok():
            QMessageBox.critical(self, "ffmpeg 없음",
                                 "ffmpeg를 설치하세요.\n  macOS: brew install ffmpeg")
            return
        self.log_msg(f"[INFO] 다운로드 시작 ({len(self.pending_jobs)}개)")
        self.progress.setMaximum(len(self.pending_jobs))
        self.progress.setValue(0)
        self._run_next()

    def _run_next(self):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            return
        if not self.pending_jobs:
            self.log_msg("[DONE] 모든 다운로드 완료!")
            self.lbl_status.setText("완료")
            self.btn_stop.setEnabled(False)
            open_folder(self.out_dir_edit.text().strip())
            return

        self.current_job = self.pending_jobs.pop(0)
        page_url, m3u8, title, out_file = self.current_job
        self.lbl_status.setText(f"다운로드 중... (남은 {len(self.pending_jobs) + 1}개)")
        r = self._row_for_current()
        if r >= 0:
            self.tbl.item(r, 1).setText("진행 중")

        headers = [f"Referer: {page_url}"]
        headers.append(
            "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        if self.driver:
            ck = build_cookie_header(self.driver, m3u8)
            if ck:
                headers.append(f"Cookie: {ck}")

        cmd = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "info", "-stats",
            "-reconnect", "1", "-reconnect_streamed", "1",
            "-reconnect_on_network_error", "1", "-reconnect_at_eof", "1",
            "-rw_timeout", "20000000", "-timeout", "20000000",
            "-headers", "\r\n".join(headers) + "\r\n",
            "-i", m3u8,
        ]
        if self.chk_mp3.isChecked():
            cmd += ["-map", "0:a:0", "-vn", "-c:a", "libmp3lame", "-b:a", "192k"]
        elif self.chk_copy.isChecked():
            cmd += ["-map", "0:v:0?", "-map", "0:a:0?", "-c", "copy"]
        else:
            cmd += ["-map", "0:v:0?", "-map", "0:a:0?",
                    "-c:v", "libx264", "-c:a", "aac", "-b:a", "192k"]
        cmd.append(out_file)

        self.log_msg(f"[RUN] {title}\n     → {out_file}")
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self._on_output)
        self.proc.finished.connect(self._on_finished)
        self.btn_stop.setEnabled(True)
        self.proc.start(cmd[0], cmd[1:])
        if not self.proc.waitForStarted(3000):
            self.log_msg("[ERROR] ffmpeg 시작 실패")
            self.btn_stop.setEnabled(False)
            self._run_next()

    def _on_output(self):
        if not self.proc:
            return
        out = bytes(self.proc.readAllStandardOutput()).decode(errors="ignore")
        if out.strip():
            self.log_msg(out)

    def _on_finished(self, code, _status):
        _, _, title, out_file = self.current_job or ("", "", "", "")
        ok = (code == 0)
        self.log_msg(f"[{'OK' if ok else 'FAIL'}] 완료(code={code}): {out_file}")
        r = self._row_for_current()
        if r >= 0:
            self.tbl.item(r, 1).setText("완료" if ok else "실패")
        self.progress.setValue(self.progress.value() + 1)
        self.btn_stop.setEnabled(False)
        self.current_job = None
        self._run_next()

    def stop_current(self):
        if self.proc and self.proc.state() != QProcess.NotRunning:
            self.log_msg("[INFO] 현재 작업 중지...")
            self.proc.kill()
            self.proc.waitForFinished(2000)
            self.btn_stop.setEnabled(False)

    def choose_out_dir(self):
        d = QFileDialog.getExistingDirectory(self, "저장 폴더 선택", self.out_dir_edit.text())
        if d:
            self.out_dir_edit.setText(d)

    @staticmethod
    def _ffmpeg_ok() -> bool:
        from shutil import which
        return which("ffmpeg") is not None


def main():
    app = QApplication(sys.argv)
    apply_theme(app)
    w = SeoulTechDownloader()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
