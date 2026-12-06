"""Bounded group voice input. OneBot supplies the audio, and decoding stays local."""
import base64
import binascii
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import wave

ASR = Path('/home/ubuntu/qq-group/asr')
MAX_WAV = 12 * 1024 * 1024
VOICE_LABEL = '[群语音]'


def is_voice(segments):
    return any(isinstance(segment, dict) and segment.get('type') == 'record'
               for segment in segments)


def candidate(event):
    message_id = str(event.get('message_id'))
    if not re.fullmatch(r'-?\d{1,20}', message_id):
        return None
    for segment in event['message']:
        if not isinstance(segment, dict) or segment.get('type') != 'record':
            continue
        data = segment.get('data')
        file = data.get('file') if isinstance(data, dict) else None
        if isinstance(file, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,200}\.(?:amr|silk|slk|wav)', file, re.I):
            return int(message_id), file
    return int(message_id), None


def identity(event):
    # QQ's native group sequence is shared, while OneBot's sequence can be local.
    seq = str(event.get('real_seq', ''))
    if re.fullmatch(r'\d{1,20}', seq) and int(seq):
        return seq
    item = candidate(event)
    return item[1] if item else None


def offline_transcript(audio):
    if not 44 <= len(audio) <= MAX_WAV:
        raise ValueError('invalid_voice_size')
    with wave.open(io.BytesIO(audio), 'rb') as wav:
        rate = wav.getframerate()
        if (wav.getnchannels() != 1 or wav.getsampwidth() != 2 or not 8000 <= rate <= 48000
                or not 0 < wav.getnframes() <= 120 * rate):
            raise ValueError('invalid_voice_format')
    with tempfile.TemporaryDirectory(prefix='group-stt-') as directory:
        file = Path(directory) / 'input.wav'
        file.write_bytes(audio)
        result = subprocess.run([str(ASR / 'venv/bin/python'), '-IB', str(Path(__file__).resolve()),
                                 str(ASR / 'model'), str(file)], env={'OMP_NUM_THREADS': '2'},
                                capture_output=True, text=True, check=True, timeout=45)
    text = json.loads(result.stdout).get('text', '')
    return re.sub(r'(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])', '', text).strip()[:4000]


def transcribe(endpoints, sources):
    verified = []
    for label, (message_id, file) in sources.items():
        endpoint = endpoints.get(label)
        if endpoint is None:
            continue
        try:
            endpoint.verify_account()
        except Exception:
            continue
        verified.append((endpoint, file))
        try:
            data = endpoint.request('fetch_ptt_text', {'message_id': message_id})
            text = data.get('text')
            if isinstance(text, str) and text.strip():
                return text.strip()[:4000], 'qq-group-native-voice'
        except Exception:
            pass
    for endpoint, file in verified:
        if not file:
            continue
        try:
            data = endpoint.request('get_record', {'file': file, 'out_format': 'wav'})
            encoded = data.get('base64')
            if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_WAV + 2) // 3):
                continue
            text = offline_transcript(base64.b64decode(encoded, validate=True))
            if text:
                return text, 'qq-group-offline-voice'
        except (AttributeError, OSError, ValueError, EOFError, RuntimeError, binascii.Error,
                wave.Error, subprocess.SubprocessError):
            continue
    return '', 'qq-group-voice'


def decode_file(model_path, file):
    import audioop
    from vosk import KaldiRecognizer, Model, SetLogLevel

    SetLogLevel(-1)
    with wave.open(file, 'rb') as wav:
        rate = wav.getframerate()
        recognizer = KaldiRecognizer(Model(model_path), 16000)
        parts = []
        resampler = None
        while chunk := wav.readframes(4000):
            if rate != 16000:
                chunk, resampler = audioop.ratecv(chunk, 2, 1, rate, 16000, resampler)
            if recognizer.AcceptWaveform(chunk):
                parts.append(json.loads(recognizer.Result())['text'])
        parts.append(json.loads(recognizer.FinalResult())['text'])
    return ' '.join(part for part in parts if part)


if __name__ == '__main__':
    print(json.dumps({'text': decode_file(*sys.argv[1:])}))
