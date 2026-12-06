"""Lectura en voz alta con la voz de Windows (System.Speech, por PowerShell), sin dependencias."""
import base64
import contextlib
import json
import os
import subprocess
import threading
from functools import cache
from pathlib import Path

from PySide6.QtCore import QObject, Signal

# Por su ruta: un powershell.exe en la carpeta del PDF no se ejecuta en su lugar
POWERSHELL = str(Path(os.environ.get("SystemRoot") or "C:/Windows") / "System32" / "WindowsPowerShell" / "v1.0"
                 / "powershell.exe")
VOICE_SETTINGS = "Configuración → Hora e idioma → Voz → Agregar voces"
NO_VOICE = (f"Windows no tiene ninguna voz en español instalada.\n\nInstálala en {VOICE_SETTINGS}, "
            "elige Español y vuelve a pulsar «Leer».")
# Velocidades de «Leer» (Rate de System.Speech, de -10 a 10): no es un multiplicador, por eso van con nombre
RATES = {"Lenta": -3, "Normal": 0, "Rápida": 3, "Muy rápida": 6}
VOICE_SETUP = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voices = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { $_.VoiceInfo })
"""
VOICE_LIST_SCRIPT = r"""
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
ConvertTo-Json -InputObject @(foreach ($voice in $voices) { @{name=$voice.Name; culture=$voice.Culture.Name} }) -Compress
"""
# Tras las preferencias, cada línea lleva «velocidad<tab>texto» y recibe «ok» o «novoice».
SPEECH_SCRIPT = VOICE_SETUP + r"""
$v = $voices | Where-Object { $_.Name -ceq $preferences[0] } | Select-Object -First 1
if (-not $v) {
  $lang = [string]$preferences[1]
  $v = $voices | Where-Object { $_.Culture.Name.StartsWith($lang, [StringComparison]::OrdinalIgnoreCase) } | Select-Object -First 1
}
if (-not $v) { $v = $voices | Where-Object { $_.Culture.Name -like 'es*' } | Select-Object -First 1 }
if (-not $v) { [Console]::Out.WriteLine('novoice'); exit }
$s.SelectVoice($v.Name)
while ($null -ne ($line = [Console]::In.ReadLine())) {
  $p = $line.Split([char]9, 2)
  if ($p.Count -eq 2) { $s.Rate = [Math]::Max(-10, [Math]::Min(10, [int]$p[0])); $line = $p[1] }
  $s.Speak($line); [Console]::Out.WriteLine('ok')
}
"""


def _powershell(script):
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]


@cache
def installed_voices():
    """Voces habilitadas de System.Speech, consultadas desde el hilo de la cinta."""
    try:
        result = subprocess.run(_powershell(VOICE_SETUP + VOICE_LIST_SCRIPT), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=10,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
        voices = json.loads(result.stdout.decode("utf-8-sig"))
        return tuple((v["name"], v["culture"]) for v in voices
                     if isinstance(v["name"], str) and v["name"] and isinstance(v["culture"], str))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return ()


class Speaker(QObject):
    """Lee en voz alta con la voz de Windows, sin dependencias: un PowerShell que vive mientras se lee y recibe un
    párrafo por línea. Parar lo cierra (la voz se calla en el acto); el siguiente «Leer» abre otro. Con la tubería
    de QProcess, PowerShell leía el primer párrafo y no veía los siguientes: una tubería normal y un hilo que
    escucha sus «ok»."""
    done = Signal()       # acabó el párrafo
    failed = Signal(str)  # el motivo, para el usuario
    heard = Signal(object, str)  # (proceso, línea), del hilo que escucha a la ventana

    def __init__(self, voice="", language="es"):
        super().__init__()
        self.proc = None
        self.rate = 0  # RATES: se aplica desde el párrafo siguiente
        self.voice, self.language = voice, language
        self._preferences = ("", "es")
        self.heard.connect(self._heard)

    def say(self, text):
        language = self.language.strip().lower().replace("_", "-").partition("-")[0] or "es"
        preferences = (self.voice, language)
        try:
            if self.proc is not None and preferences != self._preferences:
                self.stop()
            if self.proc is None:
                script = ("[Console]::InputEncoding = [Text.Encoding]::UTF8\n"
                          "$preferences = ConvertFrom-Json -InputObject ([Console]::In.ReadLine())\n"
                          + SPEECH_SCRIPT)
                self.proc = subprocess.Popen(_powershell(script), stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self._preferences = preferences
                self.proc.stdin.write((json.dumps(preferences) + "\n").encode("ascii"))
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
            self._fail(NO_VOICE if self._preferences[1] == "es" else
                       f"Windows no tiene ninguna voz instalada para el idioma del libro.\n\n"
                       f"Instálala en {VOICE_SETTINGS} y vuelve a pulsar «Leer».")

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
