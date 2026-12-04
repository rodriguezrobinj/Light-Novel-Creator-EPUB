"""Lectura en voz alta con la voz de Windows (System.Speech, por PowerShell), sin dependencias."""
import base64
import contextlib
import os
import subprocess
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

# Por su ruta: un powershell.exe en la carpeta del PDF no se ejecuta en su lugar
POWERSHELL = str(Path(os.environ.get("SystemRoot") or "C:/Windows") / "System32" / "WindowsPowerShell" / "v1.0"
                 / "powershell.exe")
NO_VOICE = ("Windows no tiene ninguna voz en español instalada.\n\nInstálala en Configuración → Hora e idioma → "
            "Voz → Agregar voces, elige Español y vuelve a pulsar «Leer».")
# Velocidades de «Leer» (Rate de System.Speech, de -10 a 10): no es un multiplicador, por eso van con nombre
RATES = {"Lenta": -3, "Normal": 0, "Rápida": 3, "Muy rápida": 6}
# Voz de Windows (System.Speech): lee una línea de la entrada («velocidad<tab>texto»), la dice y responde «ok».
# Sin voz en español, «novoice»
SPEECH_SCRIPT = r"""
[Console]::InputEncoding = [Text.Encoding]::UTF8
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'es*' } | Select-Object -First 1
if (-not $v) { [Console]::Out.WriteLine('novoice'); exit }
$s.SelectVoice($v.VoiceInfo.Name)
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $p = $line.Split([char]9, 2)
  if ($p.Count -eq 2) { $s.Rate = [Math]::Max(-10, [Math]::Min(10, [int]$p[0])); $line = $p[1] }
  $s.Speak($line); [Console]::Out.WriteLine('ok')
}
"""


class Speaker(QObject):
    """Lee en voz alta con la voz de Windows, sin dependencias: un PowerShell que vive mientras se lee y recibe un
    párrafo por línea. Parar lo cierra (la voz se calla en el acto); el siguiente «Leer» abre otro. Con la tubería
    de QProcess, PowerShell leía el primer párrafo y no veía los siguientes: una tubería normal y un hilo que
    escucha sus «ok»."""
    done = Signal()       # acabó el párrafo
    failed = Signal(str)  # el motivo, para el usuario
    heard = Signal(object, str)  # (proceso, línea), del hilo que escucha a la ventana

    def __init__(self):
        super().__init__()
        self.proc = None
        self.rate = 0  # RATES: se aplica desde el párrafo siguiente
        self.heard.connect(self._heard)

    def say(self, text):
        try:
            if self.proc is None:
                script = SPEECH_SCRIPT.encode("utf-16-le")  # -EncodedCommand: sin líos de comillas
                self.proc = subprocess.Popen(
                    [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
                     base64.b64encode(script).decode()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                threading.Thread(target=self._listen, args=(self.proc,), daemon=True).start()
            self.proc.stdin.write(f"{int(self.rate)}\t{' '.join(text.split())}\n".encode("utf-8"))
            self.proc.stdin.flush()
        except OSError:
            self._fail("No se pudo abrir la voz de Windows (PowerShell).")

    def _listen(self, proc):
        for raw in proc.stdout:  # termina al cerrarse el proceso
            try:
                self.heard.emit(proc, raw.decode("utf-8", "replace").strip())
            except RuntimeError:  # el editor ya se cerró
                return

    def _heard(self, proc, line):
        if proc is not self.proc:  # de una lectura ya parada
            return
        if line == "ok":
            self.done.emit()
        elif line == "novoice":
            self._fail(NO_VOICE)

    def _fail(self, message):
        self.stop()
        self.failed.emit(message)

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            with contextlib.suppress(OSError):
                proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(1)
