#!/usr/bin/env python3
"""Videoschnitt: Video teilen, Teile löschen, speichern."""
import os
import subprocess
import sys

from PySide6.QtCore import Qt, QProcess, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel,
                               QMessageBox, QProgressDialog, QPushButton,
                               QVBoxLayout, QWidget)


def zeit(ms):
    s, ms = divmod(int(ms), 1000)
    m, s = divmod(s, 60)
    return f"{m:02}:{s:02}.{ms // 100}"


class Leiste(QWidget):
    """Zeitleiste: Teile als Blöcke, weißer Strich = aktuelle Stelle."""
    geklickt = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(70)
        self.teile = []  # [start_ms, ende_ms, geloescht]
        self.pos = 0
        self.wahl = -1

    def laenge(self):
        return sum(b - a for a, b, _ in self.teile)

    def zeitpunkt(self):
        """Aktuelle Stelle auf der Leiste (ohne entfernte Lücken)."""
        davor = 0
        for a, b, _ in self.teile:
            if self.pos < b:
                return davor + max(self.pos - a, 0)
            davor += b - a
        return davor

    def quelle(self, t):
        """Stelle auf der Leiste -> Stelle im Originalvideo."""
        for a, b, _ in self.teile:
            if t < b - a:
                return a + max(t, 0)
            t -= b - a
        return self.teile[-1][1] if self.teile else 0

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#202830"))
        if not self.teile:
            return
        f = self.width() / self.laenge()
        davor = 0
        for i, (a, b, weg) in enumerate(self.teile):
            x, w = int(davor * f), max(int((b - a) * f) - 3, 2)
            davor += b - a
            farbe = "#5a2a2a" if weg else "#f2b134" if i == self.wahl else "#3d8b8b"
            p.fillRect(x, 6, w, self.height() - 12, QColor(farbe))
            if weg and w > 60:
                p.setPen(QColor("#e0a0a0"))
                p.drawText(x, 6, w, self.height() - 12, Qt.AlignCenter, "gelöscht")
        p.fillRect(int(self.zeitpunkt() * f), 0, 2, self.height(), QColor("white"))

    def mousePressEvent(self, e):
        self.springe(e)

    def mouseMoveEvent(self, e):
        self.springe(e)

    def springe(self, e):
        if not self.teile:
            return
        anteil = min(max(e.position().x() / self.width(), 0), 1)
        ms = self.quelle(int(anteil * self.laenge()))
        self.wahl = next((i for i, t in enumerate(self.teile) if t[0] <= ms < t[1]),
                         len(self.teile) - 1)
        self.geklickt.emit(ms)
        self.update()


class Fenster(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Videoschnitt")
        self.resize(900, 600)
        self.datei = None
        self.verlauf = []

        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        video = QVideoWidget()
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(video)

        self.leiste = Leiste()
        self.anzeige = QLabel("Öffne ein Video, um zu beginnen.")

        layout = QVBoxLayout(self)
        layout.addWidget(video, 1)
        layout.addWidget(self.leiste)
        layout.addWidget(self.anzeige)
        reihe = QHBoxLayout()
        layout.addLayout(reihe)
        for text, taste, aktion in [
            ("Öffnen (Strg+O)", "Ctrl+O", self.oeffnen),
            ("Start / Pause (Leertaste)", "Space", self.abspielen),
            ("Hier teilen (S)", "S", self.teilen),
            ("Teil löschen (Entf)", "Delete", self.loeschen),
            ("Zusammensetzen (Z)", "Z", self.zusammensetzen),
            ("Rückgängig (Strg+Z)", "Ctrl+Z", self.zurueck),
            ("Speichern (Strg+S)", "Ctrl+S", self.speichern),
        ]:
            knopf = QPushButton(text)
            knopf.setFocusPolicy(Qt.NoFocus)
            knopf.clicked.connect(aktion)
            reihe.addWidget(knopf)
            QShortcut(QKeySequence(taste), self, activated=aktion)
        for taste, schritt in [("Left", -100), ("Right", 100),
                               ("Shift+Left", -5000), ("Shift+Right", 5000)]:
            QShortcut(QKeySequence(taste), self,
                      activated=lambda s=schritt: self.gehe(
                          self.leiste.quelle(self.leiste.zeitpunkt() + s)))

        self.leiste.geklickt.connect(self.gehe)
        self.player.durationChanged.connect(self.neue_laenge)
        self.player.positionChanged.connect(self.neue_position)

    def oeffnen(self):
        pfad, _ = QFileDialog.getOpenFileName(
            self, "Video öffnen", "",
            "Videos (*.mp4 *.mkv *.mov *.webm *.avi);;Alle Dateien (*)")
        if pfad:
            self.lade(pfad)

    def lade(self, pfad):
        self.datei = os.path.abspath(pfad)
        self.leiste.teile, self.verlauf = [], []
        self.leiste.wahl, self.leiste.pos = -1, 0
        self.player.setSource(QUrl.fromLocalFile(self.datei))
        self.player.pause()

    def neue_laenge(self, ms):
        if ms > 0 and not self.leiste.teile:
            self.leiste.teile = [[0, ms, False]]
            self.neue_position(0)

    def neue_position(self, ms):
        # Beim Abspielen gelöschte Teile überspringen
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            bleibt = [(a, b) for a, b, weg in self.leiste.teile if not weg]
            if not any(a - 100 <= ms < b for a, b in bleibt):
                weiter = next((a for a, _ in bleibt if a > ms), None)
                if weiter is None:
                    self.player.pause()
                else:
                    self.player.setPosition(weiter)
                return
        self.leiste.pos = ms
        self.anzeige.setText(f"{zeit(self.leiste.zeitpunkt())} / {zeit(self.leiste.laenge())}")
        self.leiste.update()

    def gehe(self, ms):
        if not self.leiste.teile:
            return
        ms = min(max(ms, self.leiste.teile[0][0]), self.leiste.teile[-1][1])
        self.player.setPosition(ms)
        self.neue_position(ms)

    def abspielen(self):
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        elif self.datei:
            self.player.play()

    def merken(self):
        self.verlauf.append([t[:] for t in self.leiste.teile])

    def teilen(self):
        pos = self.leiste.pos
        for i, (a, b, weg) in enumerate(self.leiste.teile):
            if a + 100 < pos < b - 100:
                self.merken()
                self.leiste.teile[i:i + 1] = [[a, pos, weg], [pos, b, weg]]
                self.leiste.wahl = -1
                self.leiste.update()
                return

    def loeschen(self):
        i = self.leiste.wahl
        if 0 <= i < len(self.leiste.teile) and not self.leiste.teile[i][2]:
            self.merken()
            self.leiste.teile[i][2] = True
            self.leiste.wahl = -1
            self.leiste.update()
        else:
            self.anzeige.setText("Klicke zuerst unten auf den Teil, den du löschen willst.")

    def zusammensetzen(self):
        bleibt = [t for t in self.leiste.teile if not t[2]]
        if not bleibt or len(bleibt) == len(self.leiste.teile):
            return
        self.player.pause()
        self.merken()
        self.leiste.teile = bleibt
        self.leiste.wahl = -1
        self.gehe(bleibt[0][0])

    def zurueck(self):
        if self.verlauf:
            self.leiste.teile = self.verlauf.pop()
            self.leiste.wahl = -1
            self.neue_position(self.leiste.pos)

    def speichern(self):
        bleibt = [(a, b) for a, b, weg in self.leiste.teile if not weg]
        if not bleibt:
            QMessageBox.information(self, "Videoschnitt", "Es gibt nichts zu speichern.")
            return
        self.player.pause()
        vorschlag = os.path.splitext(self.datei)[0] + "_geschnitten.mp4"
        ziel, _ = QFileDialog.getSaveFileName(self, "Speichern unter", vorschlag,
                                              "MP4-Video (*.mp4)")
        if not ziel:
            return
        if not ziel.lower().endswith(".mp4"):
            ziel += ".mp4"
        if os.path.abspath(ziel) == self.datei:
            QMessageBox.warning(self, "Videoschnitt",
                                "Bitte wähle einen anderen Namen als beim Original.")
            return
        self.exportieren(bleibt, ziel)

    def exportieren(self, bleibt, ziel):
        ton = bool(subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
             "stream=index", "-of", "csv=p=0", self.datei],
            capture_output=True, text=True).stdout.strip())
        filter_, eingaben = [], ""
        for i, (a, b) in enumerate(bleibt):
            von, bis = a / 1000, b / 1000
            filter_.append(f"[0:V:0]trim={von}:{bis},setpts=PTS-STARTPTS[v{i}]")
            eingaben += f"[v{i}]"
            if ton:
                filter_.append(f"[0:a:0]atrim={von}:{bis},asetpts=PTS-STARTPTS[a{i}]")
                eingaben += f"[a{i}]"
        filter_.append(f"{eingaben}concat=n={len(bleibt)}:v=1:a={int(ton)}[vc]"
                       + ("[a]" if ton else ""))
        filter_.append("[vc]scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p[v]")
        args = ["-y", "-v", "error", "-progress", "pipe:1", "-i", self.datei,
                "-filter_complex", ";".join(filter_), "-map", "[v]"]
        if ton:
            args += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
        args += ["-c:v", "libx264", "-crf", "20", "-preset", "veryfast", ziel]

        gesamt = sum(b - a for a, b in bleibt)
        balken = QProgressDialog("Video wird gespeichert …", "Abbrechen", 0, 100, self)
        balken.setWindowModality(Qt.WindowModal)
        balken.setAutoClose(False)
        balken.setAutoReset(False)
        prozess = QProcess(self)
        abbruch = []

        def fortschritt():
            for z in bytes(prozess.readAllStandardOutput()).decode(errors="ignore").splitlines():
                wert = z.partition("=")[2]
                if z.startswith("out_time_us=") and wert.isdigit():
                    balken.setValue(min(int(int(wert) / 10 / gesamt), 99))

        def abbrechen():
            abbruch.append(True)
            prozess.kill()

        def fertig(code, _status):
            balken.canceled.disconnect(abbrechen)
            balken.close()
            if abbruch:
                if os.path.exists(ziel):
                    os.remove(ziel)
            elif code == 0:
                QMessageBox.information(self, "Videoschnitt", f"Gespeichert:\n{ziel}")
            else:
                fehler = bytes(prozess.readAllStandardError()).decode(errors="ignore")
                QMessageBox.critical(self, "Speichern fehlgeschlagen", fehler[-1500:])

        prozess.readyReadStandardOutput.connect(fortschritt)
        prozess.finished.connect(fertig)
        balken.canceled.connect(abbrechen)
        prozess.start("ffmpeg", args)
        balken.show()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    fenster = Fenster()
    fenster.show()
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        fenster.lade(sys.argv[1])
    sys.exit(app.exec())
