/*
  Z9740 咀嚼检测 - 灵敏度优化版 (抗心跳 + Python 绘图适配)
*/

const int ADC_PIN = 34;
const int SAMPLE_RATE_HZ = 1000;
const int SAMPLE_INTERVAL_US = 1000000 / SAMPLE_RATE_HZ;

float hp = 0.0f;
int lastRaw = 2048;
const float HPF_ALPHA = 0.85f; 

float fastEnv = 0.0f;
float slowEnv = 0.0f;
float noiseFloor = 5.0f; 
float chewScore = 0.0f;
float threshold = 15.0f;

bool inMotion = false;
bool chewingLock = false;
unsigned long motionStartMs = 0;
unsigned long lastChewMs = 0;
int chewEventDisplay = 0;
int speechEventDisplay = 0;

const float FAST_ENV_ALPHA = 0.25f;  
const float SLOW_ENV_ALPHA = 0.012f; 
const float THRESH_K = 1.4f;         
const float MIN_THRESHOLD = 8.0f;    
const int REFRACTORY_MS = 450;
const int SPEECH_MIN_MS = 120;
const int SPEECH_LONG_MS = 800;

unsigned long lastSampleUs = 0;
unsigned long lastSerialMs = 0; // 新增：用于控制串口发送频率

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  analogSetPinAttenuation(ADC_PIN, ADC_11db);
  delay(100);
  lastRaw = analogRead(ADC_PIN);
}

void loop() {
  unsigned long nowUs = micros();
  if (nowUs - lastSampleUs >= SAMPLE_INTERVAL_US) {
    lastSampleUs += SAMPLE_INTERVAL_US;
    unsigned long nowMs = millis();
    int raw = analogRead(ADC_PIN);

    hp = HPF_ALPHA * (hp + raw - lastRaw);
    lastRaw = raw;
    float absHp = fabs(hp);

    fastEnv = (1.0f - FAST_ENV_ALPHA) * fastEnv + FAST_ENV_ALPHA * absHp;
    slowEnv = (1.0f - SLOW_ENV_ALPHA) * slowEnv + SLOW_ENV_ALPHA * absHp;
    chewScore = max(0.0f, fastEnv - slowEnv);
    
    if (chewScore < threshold * 0.6f) {
      noiseFloor = 0.9995f * noiseFloor + 0.0005f * chewScore;
    }
    threshold = max(MIN_THRESHOLD, noiseFloor * THRESH_K);

    bool motionNow = chewScore > threshold;
    if (motionNow && !inMotion) {
      inMotion = true;
      motionStartMs = nowMs;
    }

    if (!motionNow && inMotion) {
      unsigned long duration = nowMs - motionStartMs;
      if (duration >= 15 && duration <= 500 && (nowMs - lastChewMs > REFRACTORY_MS) && !chewingLock) {
        lastChewMs = nowMs;
        chewEventDisplay = 100; // 适配 Python，给一个 100 的脉冲即可
      } else if (duration >= SPEECH_MIN_MS) {
        speechEventDisplay = 100;
      }
      inMotion = false;
      chewingLock = false;
    }

    if (inMotion && (nowMs - motionStartMs > SPEECH_LONG_MS)) {
      chewingLock = true;
      speechEventDisplay = 100;
    }
    if (chewEventDisplay > 0) {
      chewEventDisplay -= 5; 
      if (chewEventDisplay < 0) chewEventDisplay = 0;
    }
    if (speechEventDisplay > 0) {
      speechEventDisplay -= 3;
      if (speechEventDisplay < 0) speechEventDisplay = 0;
    }

    // ==========================================
    // 关键修复：去除加法偏移量，使用逗号分隔，并降频至 100Hz 发送
    // ==========================================
    if (nowMs - lastSerialMs >= 10) {
      lastSerialMs = nowMs;
      Serial.print(hp); Serial.print(",");
      Serial.print(chewScore); Serial.print(",");
      Serial.print(threshold); Serial.print(",");
      Serial.print(chewEventDisplay); Serial.print(",");
      Serial.println(speechEventDisplay);
    }
  }
}
