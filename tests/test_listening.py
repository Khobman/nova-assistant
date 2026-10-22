"""v0.7: listening - right mic, neural speech detection, a forgiving "Nova" check, no hallucinated commands."""
import numpy as np
import pytest

from nova.voice import mic as M
from nova.voice.stt import clean_transcript, repetitive
from nova.voice.vad import normalize
from nova.voice.wake import find_wake


@pytest.mark.parametrize("text,rest", [
    ("Nova, open YouTube.", "open youtube"), ("Hey Nova open spotify", "open spotify"),
    ("Noah, play Drake.", "play drake"), ("No va, set a timer", "set a timer"), ("Nolva what time is it", "what time is it"),
    ("Okay Nova.", ""), ("nova's weather tomorrow", "weather tomorrow"), ("Know va, stop", "stop"),
    ("um hey Nova what", "what"), ("Noba play music", "play music"),
])
def test_wake_heard(text, rest):
    assert find_wake(text) == (True, rest)


@pytest.mark.parametrize("text", ["Never mind", "Navy blue is nice", "Nothing to see here", "Nova Scotia is cold",
                                  "I said Nova open youtube", "Novel ideas", "November rain", "Now open spotify",
                                  "No, I said Spotify", "", "Nobody knows"])
def test_not_wake(text):
    assert find_wake(text)[0] is False


def test_hallucination_filters():
    assert repetitive("Google Docs, Google Docs, Google Drive, Spotify, Spotify,")
    assert repetitive("I know it's true, I know it's true, I know it's true")
    assert not repetitive("Nova, play bye bye bye by NSYNC")
    assert not repetitive("Nova, play Shake It Off by Taylor Swift on Spotify")
    assert clean_transcript("Thank you.") == "" and clean_transcript("Thanks for watching!") == ""
    assert clean_transcript("Okay", conf=-0.2) == "Okay"          # a clear "okay" is a real answer
    assert clean_transcript("Okay", conf=-1.2) == ""              # a mumbled one from noise isn't


def test_quiet_speech_is_leveled_without_clipping():
    t = np.arange(16000) / 16000
    quiet = (np.sin(2 * np.pi * 220 * t) * 280).astype(np.int16)
    out = np.frombuffer(normalize(quiet.tobytes()), np.int16).astype(np.float32)
    assert 1800 < np.sqrt(np.mean(out ** 2)) < 3200 and np.abs(out).max() < 32767
    loud = (np.sin(2 * np.pi * 220 * t) * 20000).astype(np.int16)
    assert normalize(loud.tobytes()) == loud.tobytes()             # already loud: untouched


def test_neural_speech_detector_ignores_noise():
    from nova.voice.vad import VadSegmenter
    seg = VadSegmenter()
    noise = np.random.default_rng(1).normal(0, 400, 16000 * 4).astype(np.int16).tobytes()
    got = []
    for i in range(0, len(noise), 3200):
        got += seg.feed(noise[i:i + 3200])
    assert got == []


def test_picks_real_mic_over_virtual():
    mics = [M.Mic(1, "SteelSeries Sonar - Microphone", default=True), M.Mic(2, "Headset Microphone (Oculus Virt"),
            M.Mic(3, "Microphone (Arctis Nova 7)"), M.Mic(49, "Stereo Mix (Realtek HD Audio")]
    assert M.choose("auto", mics).index == 3
    assert M.choose("SteelSeries Sonar - Microphone", mics).index == 1          # your explicit choice wins
    assert M.choose("auto", [M.Mic(5, "Microphone (USB Audio)", default=True), mics[2]]).index == 5
    assert M.choose("Microphone (Arctis Nova 7) long name cut by Windows", mics).index == 3
    assert M.choose("auto", []) is None


def test_handsfree_needs_nova_then_transcribes(monkeypatch):
    from nova.voice.handsfree import HandsFree

    class T:
        def __init__(self):
            self.quick_calls = self.full_calls = 0

        def quick(self, pcm, prompt=""):
            self.quick_calls += 1
            return pcm.decode()

        def transcribe(self, pcm, prompt=""):
            self.full_calls += 1
            return pcm.decode().replace("Noah", "Nova")

        def load(self):
            return True
    t, got = T(), []
    hf = HandsFree(None, on_command=got.append, transcriber=t)
    hf._handle_audio(b"we should get pizza tonight")
    assert got == [] and t.full_calls == 0              # no "Nova": only the cheap check ran
    hf._handle_audio(b"Noah, play Drake")
    assert got == ["play drake"] and t.full_calls == 1
