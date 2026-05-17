from pathlib import Path
import sys
import time

import pygame


BASE_DIR = Path(__file__).resolve().parent
LOOP_DIR = BASE_DIR / "loop2"
WINDOW_SIZE = (820, 460)
BG_COLOR = (18, 20, 24)
TEXT_COLOR = (232, 235, 238)
MUTED_COLOR = (150, 154, 160)
ACCENT_COLOR = (128, 210, 176)
WARN_COLOR = (238, 178, 112)
FAST_COLOR = (232, 120, 112)
FAST_CPM_THRESHOLD = 90
ACTIVE_TIMEOUT_MS = 2600

LAYER_SPECS = [
    {
        "name": "base",
        "files": ["layer_base_loop.wav", "layer_base_loop.mp3", "main_sweet_slow_loop.mp3"],
        "base_volume": 0.55,
        "description": "always-on simple background",
    },
    {
        "name": "chew",
        "files": ["layer_chew_pulse_loop.wav", "layer_chew_pulse_loop.mp3"],
        "base_volume": 0.5,
        "description": "smoothly fades in while chewing is active",
    },
    {
        "name": "sweet",
        "files": ["layer_sweet_loop.wav", "layer_sweet_loop.mp3"],
        "base_volume": 0.46,
        "description": "fades in when chewing rhythm is stable",
    },
]


def find_layer_file(spec: dict) -> Path | None:
    for filename in spec["files"]:
        for folder in (LOOP_DIR, BASE_DIR):
            path = folder / filename
            if path.exists():
                return path
    return None


def init_audio() -> None:
    pygame.mixer.pre_init(frequency=44100, size=-16, channels=2, buffer=512)
    pygame.init()
    pygame.mixer.set_num_channels(12)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def draw_text(surface, font, text, position, color=TEXT_COLOR):
    rendered = font.render(text, True, color)
    surface.blit(rendered, position)


class AudioLayer:
    def __init__(self, spec: dict):
        self.name = spec["name"]
        self.description = spec["description"]
        self.path = find_layer_file(spec)
        self.sound = pygame.mixer.Sound(str(self.path)) if self.path else None
        self.channel = None
        self.current_volume = 0.0
        self.target_volume = 0.0
        self.base_volume = spec["base_volume"]

    @property
    def available(self) -> bool:
        return self.sound is not None

    def start(self) -> None:
        if not self.available:
            return
        self.channel = pygame.mixer.find_channel()
        if self.channel is not None:
            self.channel.play(self.sound, loops=-1, fade_ms=600)
            self.channel.set_volume(0.0)

    def update(self, muted: bool) -> None:
        if self.channel is None:
            return
        target = 0.0 if muted else self.target_volume
        self.current_volume += (target - self.current_volume) * 0.045
        if abs(target - self.current_volume) < 0.003:
            self.current_volume = target
        self.channel.set_volume(self.current_volume)

    def stop(self) -> None:
        if self.channel is not None:
            self.channel.fadeout(500)


def estimate_cpm(intervals: list[int]) -> float:
    if not intervals:
        return 0.0
    recent = intervals[-3:]
    mean_interval = sum(recent) / len(recent)
    if mean_interval <= 0:
        return 0.0
    return 60000 / mean_interval


def rhythm_stability(intervals: list[int]) -> float:
    if len(intervals) < 3:
        return 0.0
    recent = intervals[-5:]
    mean = sum(recent) / len(recent)
    if mean <= 0:
        return 0.0
    variance = sum((value - mean) ** 2 for value in recent) / len(recent)
    variation = (variance ** 0.5) / mean
    return clamp(1.0 - variation / 0.22)


def apply_layer_targets(
    layers: dict[str, AudioLayer],
    active: bool,
    fast: bool,
    stable: bool,
    master_volume: float,
) -> str:
    layers["base"].target_volume = layers["base"].base_volume * master_volume

    if not active:
        layers["chew"].target_volume = 0.0
        layers["sweet"].target_volume = 0.0
        return "pause / base only"

    if fast:
        layers["base"].target_volume = 0.0
        layers["chew"].target_volume = layers["chew"].base_volume * master_volume
        layers["sweet"].target_volume = 0.0
        return "too fast / chew layer only"

    layers["chew"].target_volume = layers["chew"].base_volume * master_volume
    layers["sweet"].target_volume = layers["sweet"].base_volume * master_volume if stable else 0.0
    return "stable / sweet layer" if stable else "chewing / pleasant layer"


def run_check() -> None:
    init_audio()
    layer_objects = [AudioLayer(spec) for spec in LAYER_SPECS]
    if not layer_objects[0].available:
        raise FileNotFoundError("Missing base layer: layer_base_loop.wav/mp3 or main_sweet_slow_loop.mp3")
    if not layer_objects[1].available:
        raise FileNotFoundError("Missing chew layer: layer_chew_pulse_loop.wav/mp3")
    if not layer_objects[2].available:
        raise FileNotFoundError("Missing sweet layer: layer_sweet_loop.wav/mp3")
    for layer in layer_objects:
        layer.start()
    layer_objects[0].target_volume = 0.25
    start = time.time()
    while time.time() - start < 0.4:
        for layer in layer_objects:
            layer.update(False)
        time.sleep(0.02)
    for layer in layer_objects:
        layer.stop()
    pygame.quit()
    print("Layer demo check passed.")


def main() -> None:
    init_audio()
    layer_list = [AudioLayer(spec) for spec in LAYER_SPECS]
    layers = {layer.name: layer for layer in layer_list}
    if not layers["base"].available:
        raise FileNotFoundError("Missing base layer: layer_base_loop.wav/mp3 or main_sweet_slow_loop.mp3")
    if not layers["chew"].available:
        raise FileNotFoundError("Missing chew layer: layer_chew_pulse_loop.wav/mp3")
    if not layers["sweet"].available:
        raise FileNotFoundError("Missing sweet layer: layer_sweet_loop.wav/mp3")

    for layer in layer_list:
        layer.start()

    screen = pygame.display.set_mode(WINDOW_SIZE)
    pygame.display.set_caption("Layered Chew Audio Demo")
    clock = pygame.time.Clock()
    title_font = pygame.font.Font(None, 34)
    body_font = pygame.font.Font(None, 25)
    small_font = pygame.font.Font(None, 20)

    master_volume = 0.9
    muted = False
    chew_count = 0
    last_chew_ms = 0
    last_trigger_ms = 0
    intervals = []
    current_cpm = 0.0
    stability = 0.0
    state_label = "pause / base only"

    running = True
    while running:
        now_ms = pygame.time.get_ticks()
        active = now_ms - last_chew_ms < ACTIVE_TIMEOUT_MS
        fast = active and len(intervals) >= 2 and current_cpm > FAST_CPM_THRESHOLD
        if not active:
            intervals = []
            current_cpm = 0.0
            stability = 0.0

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key in (pygame.K_ESCAPE, pygame.K_q):
                    running = False
                elif event.key == pygame.K_SPACE:
                    if last_chew_ms > 0:
                        interval = now_ms - last_chew_ms
                        if 250 <= interval <= 2500:
                            intervals.append(interval)
                            intervals = intervals[-6:]
                            current_cpm = estimate_cpm(intervals)
                            stability = rhythm_stability(intervals)
                    last_chew_ms = now_ms
                    last_trigger_ms = now_ms
                    chew_count += 1
                elif event.key in (pygame.K_UP, pygame.K_w):
                    master_volume = clamp(master_volume + 0.05)
                elif event.key in (pygame.K_DOWN, pygame.K_s):
                    master_volume = clamp(master_volume - 0.05)
                elif event.key == pygame.K_m:
                    muted = not muted

        fast = active and len(intervals) >= 2 and current_cpm > FAST_CPM_THRESHOLD
        stable = active and not fast and stability >= 0.62
        state_label = apply_layer_targets(layers, active, fast, stable, master_volume)
        for layer in layer_list:
            layer.update(muted)

        screen.fill(BG_COLOR)
        draw_text(screen, title_font, "Layered Chew Audio Demo", (34, 28), ACCENT_COLOR)
        draw_text(screen, body_font, "SPACE simulates chewing. The chew layer fades in, then fades out after a pause.", (36, 82))
        state_color = FAST_COLOR if fast else (ACCENT_COLOR if active else MUTED_COLOR)
        draw_text(screen, body_font, f"State: {state_label}", (36, 132), state_color)
        draw_text(screen, body_font, f"Chew triggers: {chew_count}", (36, 164))
        draw_text(screen, body_font, f"Estimated CPM: {current_cpm:.1f}", (36, 196))
        draw_text(screen, body_font, f"Rhythm stability: {stability:.2f}", (36, 228))
        draw_text(screen, body_font, f"Master volume: {master_volume:.2f}", (36, 260))

        if muted:
            draw_text(screen, body_font, "Muted", (36, 300), WARN_COLOR)
        elif now_ms - last_trigger_ms < 180:
            draw_text(screen, body_font, "Chew detected", (36, 300), state_color)
        else:
            draw_text(screen, body_font, "Layers fade smoothly", (36, 300), MUTED_COLOR)

        draw_text(screen, small_font, "Layers:", (430, 124), TEXT_COLOR)
        for index, layer in enumerate(layer_list):
            y = 154 + index * 54
            status = "loaded" if layer.available else "missing"
            color = TEXT_COLOR if layer.available else WARN_COLOR
            draw_text(screen, small_font, f"{layer.name}: {status}  vol {layer.current_volume:.2f}", (430, y), color)
            draw_text(screen, small_font, layer.description, (430, y + 22), MUTED_COLOR)

        controls = "SPACE chew | UP/DOWN volume | M mute | ESC/Q quit"
        draw_text(screen, small_font, controls, (36, 402), MUTED_COLOR)

        pygame.display.flip()
        clock.tick(60)

    for layer in layer_list:
        layer.stop()
    pygame.time.wait(550)
    pygame.quit()


if __name__ == "__main__":
    if "--check" in sys.argv:
        run_check()
    else:
        main()
