from collections import deque
from pathlib import Path
import csv
import datetime
import threading
import time

import matplotlib.animation as animation
import matplotlib.pyplot as plt
from matplotlib.widgets import Button
import pygame
import serial


BASE_DIR = Path(__file__).resolve().parent
LOOP_DIR = BASE_DIR / "loop2"

SERIAL_PORT = "COM5"
BAUD_RATE = 115200
MAX_POINTS = 300

FAST_CPM_THRESHOLD = 90
FAST_WINDOW_SIZE = 5
FAST_HIT_COUNT = 3
STABLE_THRESHOLD = 0.62
ACTIVE_TIMEOUT_S = 2.6
MIN_INTERVAL_S = 0.25
MAX_INTERVAL_S = 2.5
MASTER_VOLUME = 0.9

LAYER_SPECS = [
    {
        "name": "base",
        "files": ["layer_base_loop.wav", "layer_base_loop.mp3", "main_sweet_slow_loop.mp3"],
        "base_volume": 0.55,
    },
    {
        "name": "chew",
        "files": ["layer_chew_pulse_loop.wav", "layer_chew_pulse_loop.mp3"],
        "base_volume": 0.50,
    },
    {
        "name": "sweet",
        "files": ["layer_sweet_loop.wav", "layer_sweet_loop.mp3"],
        "base_volume": 0.46,
    },
]


data_hp = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_score = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_thresh = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_event = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_speech = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)

state_lock = threading.Lock()
is_running = True
is_recording = False
csv_file = None
csv_writer = None
record_start_time = 0.0

last_event_val = 0.0
last_speech_time = 0.0
last_chew_time = 0.0
chew_count = 0
current_cpm = 0.0
rhythm_stability_value = 0.0
audio_state = "pause / base only"
chew_intervals = deque(maxlen=6)
recent_fast_hits = deque(maxlen=FAST_WINDOW_SIZE)


def find_layer_file(spec):
    for filename in spec["files"]:
        for folder in (LOOP_DIR, BASE_DIR):
            path = folder / filename
            if path.exists():
                return path
    return None


def clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


class AudioLayer:
    def __init__(self, spec):
        self.name = spec["name"]
        self.path = find_layer_file(spec)
        self.sound = pygame.mixer.Sound(str(self.path)) if self.path else None
        self.channel = None
        self.current_volume = 0.0
        self.target_volume = 0.0
        self.base_volume = spec["base_volume"]

    @property
    def available(self):
        return self.sound is not None

    def start(self):
        if not self.available:
            return
        self.channel = pygame.mixer.find_channel()
        if self.channel is not None:
            self.channel.play(self.sound, loops=-1, fade_ms=600)
            self.channel.set_volume(0.0)

    def update(self):
        if self.channel is None:
            return
        self.current_volume += (self.target_volume - self.current_volume) * 0.045
        if abs(self.target_volume - self.current_volume) < 0.003:
            self.current_volume = self.target_volume
        self.channel.set_volume(self.current_volume)

    def stop(self):
        if self.channel is not None:
            self.channel.fadeout(500)


def init_audio_layers():
    pygame.mixer.pre_init(frequency=44100, size=-16, channels=2, buffer=512)
    pygame.mixer.init()
    pygame.mixer.set_num_channels(12)

    layer_list = [AudioLayer(spec) for spec in LAYER_SPECS]
    layers = {layer.name: layer for layer in layer_list}

    missing = [layer.name for layer in layer_list if not layer.available]
    if missing:
        names = ", ".join(missing)
        raise FileNotFoundError(f"Missing audio layer(s): {names}. Check files in {LOOP_DIR}")

    for layer in layer_list:
        layer.start()
    return layer_list, layers


def estimate_cpm(intervals):
    if not intervals:
        return 0.0
    recent = list(intervals)[-3:]
    mean_interval = sum(recent) / len(recent)
    if mean_interval <= 0:
        return 0.0
    return 60.0 / mean_interval


def rhythm_stability(intervals):
    if len(intervals) < 3:
        return 0.0
    recent = list(intervals)[-5:]
    mean = sum(recent) / len(recent)
    if mean <= 0:
        return 0.0
    variance = sum((value - mean) ** 2 for value in recent) / len(recent)
    variation = (variance ** 0.5) / mean
    return clamp(1.0 - variation / 0.22)


def note_chew_event(now):
    global last_chew_time, chew_count, current_cpm, rhythm_stability_value

    if last_chew_time > 0:
        interval = now - last_chew_time
        if MIN_INTERVAL_S <= interval <= MAX_INTERVAL_S:
            chew_intervals.append(interval)
            recent_fast_hits.append(60.0 / interval > FAST_CPM_THRESHOLD)
            current_cpm = estimate_cpm(chew_intervals)
            rhythm_stability_value = rhythm_stability(chew_intervals)
        elif interval > MAX_INTERVAL_S:
            chew_intervals.clear()
            recent_fast_hits.clear()
            current_cpm = 0.0
            rhythm_stability_value = 0.0

    last_chew_time = now
    chew_count += 1


def update_audio_targets(layers):
    global current_cpm, rhythm_stability_value, audio_state

    with state_lock:
        now = time.time()
        active = last_chew_time > 0 and now - last_chew_time < ACTIVE_TIMEOUT_S

        if not active:
            chew_intervals.clear()
            recent_fast_hits.clear()
            current_cpm = 0.0
            rhythm_stability_value = 0.0

        fast = active and len(recent_fast_hits) >= FAST_HIT_COUNT and sum(recent_fast_hits) >= FAST_HIT_COUNT
        stable = active and not fast and rhythm_stability_value >= STABLE_THRESHOLD

        layers["base"].target_volume = layers["base"].base_volume * MASTER_VOLUME

        if not active:
            layers["chew"].target_volume = 0.0
            layers["sweet"].target_volume = 0.0
            audio_state = "pause / base only"
        elif fast:
            layers["base"].target_volume = 0.0
            layers["chew"].target_volume = layers["chew"].base_volume * MASTER_VOLUME
            layers["sweet"].target_volume = 0.0
            audio_state = "too fast / chew layer only"
        else:
            layers["chew"].target_volume = layers["chew"].base_volume * MASTER_VOLUME
            layers["sweet"].target_volume = layers["sweet"].base_volume * MASTER_VOLUME if stable else 0.0
            audio_state = "stable / sweet layer" if stable else "chewing / pleasant layer"

    for layer in layers.values():
        layer.update()


def serial_reader():
    global is_running, is_recording, csv_file, csv_writer, record_start_time
    global last_event_val, last_speech_time

    try:
        ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.1)
        print(f"Connected to {SERIAL_PORT} at {BAUD_RATE}.")

        while is_running:
            if not ser.in_waiting:
                time.sleep(0.002)
                continue

            line = ser.readline().decode("utf-8", errors="ignore").strip()
            if not line:
                continue

            parts = line.split(",")
            if len(parts) < 4:
                continue

            try:
                hp_val = float(parts[0])
                score_val = float(parts[1])
                thresh_val = float(parts[2])
                event_val = float(parts[3])
                speech_val = float(parts[4]) if len(parts) >= 5 else 0.0
            except ValueError:
                continue

            now = time.time()
            with state_lock:
                if speech_val > 0:
                    last_speech_time = now

                if event_val > 0 and last_event_val == 0:
                    note_chew_event(now)
                last_event_val = event_val

                data_hp.append(hp_val)
                data_score.append(score_val)
                data_thresh.append(thresh_val)
                data_event.append(event_val)
                data_speech.append(speech_val)

                if is_recording and csv_writer is not None:
                    elapsed_time = round(now - record_start_time, 3)
                    csv_writer.writerow([
                        elapsed_time,
                        hp_val,
                        score_val,
                        thresh_val,
                        event_val,
                        speech_val,
                        round(current_cpm, 1),
                        round(rhythm_stability_value, 3),
                        audio_state,
                    ])
    except Exception as exc:
        print(f"Serial error: {exc}")
        is_running = False


def start_record(event):
    global is_recording, csv_file, csv_writer, record_start_time

    if is_recording:
        return

    current_time_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"Trial_Data_{current_time_str}.csv"
    csv_file = open(filename, mode="w", newline="")
    csv_writer = csv.writer(csv_file)
    csv_writer.writerow([
        "Time(s)",
        "HPF_Vibration",
        "Chew_Score",
        "Dynamic_Threshold",
        "Event_Trigger",
        "Speech_or_NonChew",
        "Frequency(CPM)",
        "Rhythm_Stability",
        "Audio_State",
    ])
    record_start_time = time.time()
    is_recording = True
    btn_start.color = "lightgreen"
    btn_start.label.set_text("Recording...")
    plt.draw()
    print(f"Recording started: {filename}")


def stop_record(event):
    global is_recording, csv_file, csv_writer

    if not is_recording:
        return

    is_recording = False
    if csv_file is not None:
        csv_file.close()
        csv_file = None
        csv_writer = None

    btn_start.color = "lightgoldenrodyellow"
    btn_start.label.set_text("Start Recording")
    plt.draw()
    print("Recording stopped.")


layer_list, layers = init_audio_layers()

thread = threading.Thread(target=serial_reader, daemon=True)
thread.start()

fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 7.5))
plt.subplots_adjust(bottom=0.2, top=0.86)
fig.canvas.manager.set_window_title("Mastication Analysis + Music Feedback")

text_cpm = fig.text(0.5, 0.955, "Chewing Frequency: 0.0 CPM", fontsize=15, fontweight="bold", ha="center")
text_state = fig.text(0.5, 0.92, "Audio State: pause / base only", fontsize=12, fontweight="bold", ha="center")
text_speech = fig.text(0.5, 0.89, "Speech / non-chew: idle", fontsize=11, ha="center", color="gray")

line_hp, = ax1.plot(data_hp, color="gray", label="Vibration (HPF)")
ax1.set_ylim(-150, 150)
ax1.set_title("Sensor Vibration Signal")
ax1.set_ylabel("Amplitude")
ax1.legend(loc="upper right")
ax1.grid(True, linestyle="--", alpha=0.5)

line_score, = ax2.plot(data_score, color="blue", label="Chew Score")
line_thresh, = ax2.plot(data_thresh, color="red", linestyle="--", label="Threshold")
line_event, = ax2.plot(data_event, color="green", linewidth=2, label="Chew Event")
line_speech, = ax2.plot(data_speech, color="orange", linewidth=2, label="Speech / Non-chew")
ax2.set_ylim(-10, 120)
ax2.set_title("Detection Algorithm")
ax2.set_xlabel("Time (Frames)")
ax2.set_ylabel("Score / Event")
ax2.legend(loc="upper right")
ax2.grid(True, linestyle="--", alpha=0.5)

ax_start = plt.axes([0.3, 0.05, 0.15, 0.075])
ax_stop = plt.axes([0.55, 0.05, 0.15, 0.075])
btn_start = Button(ax_start, "Start Recording", color="lightgoldenrodyellow", hovercolor="0.975")
btn_stop = Button(ax_stop, "Stop Recording", color="lightsalmon", hovercolor="red")
btn_start.on_clicked(start_record)
btn_stop.on_clicked(stop_record)


def update(frame):
    update_audio_targets(layers)

    with state_lock:
        cpm_snapshot = current_cpm
        stability_snapshot = rhythm_stability_value
        state_snapshot = audio_state
        speech_age = time.time() - last_speech_time

        line_hp.set_ydata(data_hp)
        line_score.set_ydata(data_score)
        line_thresh.set_ydata(data_thresh)
        line_event.set_ydata(data_event)
        line_speech.set_ydata(data_speech)

    if cpm_snapshot > 0:
        text_cpm.set_text(f"Chewing Frequency: {cpm_snapshot:.1f} CPM | Stability: {stability_snapshot:.2f}")
        text_cpm.set_color("darkgreen" if cpm_snapshot <= FAST_CPM_THRESHOLD else "darkred")
    else:
        text_cpm.set_text("Chewing Frequency: 0.0 CPM")
        text_cpm.set_color("darkred")

    text_state.set_text(f"Audio State: {state_snapshot}")
    text_state.set_color("darkred" if "too fast" in state_snapshot else "darkgreen")

    if speech_age < 1.0:
        text_speech.set_text("Speech / non-chew: detected")
        text_speech.set_color("darkorange")
    else:
        text_speech.set_text("Speech / non-chew: idle")
        text_speech.set_color("gray")

    return line_hp, line_score, line_thresh, line_event, line_speech, text_cpm, text_state, text_speech


ani = animation.FuncAnimation(fig, update, interval=30, blit=False, cache_frame_data=False)

try:
    plt.show()
except KeyboardInterrupt:
    pass
finally:
    is_running = False
    if is_recording and csv_file is not None:
        csv_file.close()
    for audio_layer in layer_list:
        audio_layer.stop()
    pygame.time.wait(550)
    pygame.mixer.quit()
    print("Program exited.")
