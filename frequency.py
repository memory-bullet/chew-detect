import serial
import threading
import matplotlib.pyplot as plt
import matplotlib.animation as animation
from matplotlib.widgets import Button
from collections import deque
import csv
import time
import datetime
plt.rcParams['font.sans-serif'] = ['SimHei', 'Microsoft YaHei', 'SimSun'] # 优先使用黑体或微软雅黑
plt.rcParams['axes.unicode_minus'] = False # 确保负号正常显示

# --- 配置区 ---
SERIAL_PORT = 'COM5'  # 请确认端口号
BAUD_RATE = 115200
MAX_POINTS = 300      # 屏幕实时显示的最多数据点数

# --- 实时绘图数据容器 ---
data_hp = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_score = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_thresh = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_event = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)
data_speech = deque([0.0] * MAX_POINTS, maxlen=MAX_POINTS)

# --- 系统控制与频率计算变量 ---
is_running = True
is_recording = False
csv_file = None
csv_writer = None
record_start_time = 0

last_event_val = 0
last_speech_time = 0
last_chew_time = 0
current_cpm = 0.0
# 用一个队列保存最近 3 次的瞬时频率，用来做平滑平均，防止数值乱跳
cpm_buffer = deque(maxlen=3) 

# --- 1. 后台读取串口与频率计算线程 ---
def serial_reader():
    global is_running, is_recording, csv_file, csv_writer, record_start_time
    global last_event_val, last_speech_time, last_chew_time, current_cpm, cpm_buffer
    
    try:
        ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=0.1)
        print(f"✅ 成功连接 {SERIAL_PORT}！波形已就绪。")
        
        while is_running:
            if ser.in_waiting:
                line = ser.readline().decode('utf-8', errors='ignore').strip()
                if not line:
                    continue
                
                parts = line.split(',')
                if len(parts) >= 4:
                    try:
                        hp_val = float(parts[0])
                        score_val = float(parts[1])
                        thresh_val = float(parts[2])
                        event_val = float(parts[3])
                        speech_val = float(parts[4]) if len(parts) >= 5 else 0.0
                        
                        now = time.time()
                        if speech_val > 0:
                            last_speech_time = now
                        
                        # --- 核心：频率计算逻辑 ---
                        # 检测脉冲上升沿 (从 0 变成大于 0)
                        if event_val > 0 and last_event_val == 0:
                            if last_chew_time > 0:
                                interval = now - last_chew_time
                                # 合理的咀嚼间隔: 0.3秒(200 CPM) 到 2.5秒(24 CPM) 之间
                                if 0.3 < interval < 2.5:
                                    inst_cpm = 60.0 / interval
                                    cpm_buffer.append(inst_cpm)
                                    # 取最近几次的平均值作为当前频率
                                    current_cpm = sum(cpm_buffer) / len(cpm_buffer)
                                elif interval >= 2.5:
                                    # 间隔太久，说明是新的一口，重置计算
                                    cpm_buffer.clear()
                                    current_cpm = 0.0
                            last_chew_time = now
                        last_event_val = event_val
                        
                        # 如果距离上次咀嚼超过 2.5 秒，频率自动归零
                        if current_cpm > 0 and (now - last_chew_time > 2.5):
                            current_cpm = 0.0
                            cpm_buffer.clear()
                        # ----------------------------
                        
                        data_hp.append(hp_val)
                        data_score.append(score_val)
                        data_thresh.append(thresh_val)
                        data_event.append(event_val)
                        data_speech.append(speech_val)
                        
                        # 如果处于录制状态，写入 CSV（多加一列 CPM）
                        if is_recording and csv_writer is not None:
                            elapsed_time = round(now - record_start_time, 3)
                            csv_writer.writerow([elapsed_time, hp_val, score_val, thresh_val, event_val, speech_val, round(current_cpm, 1)])
                            
                    except ValueError:
                        pass
    except Exception as e:
        print(f"❌ 串口错误: {e}")
        is_running = False

thread = threading.Thread(target=serial_reader, daemon=True)
thread.start()

# --- 2. 界面与交互按键设置 ---
fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 7.5))
plt.subplots_adjust(bottom=0.2, top=0.88) 
fig.canvas.manager.set_window_title('Mastication Real-time Analysis')

# 在画面正上方添加一个大字号的文本，用于实时显示频率
text_cpm = fig.text(0.5, 0.94, '咀嚼频率: 0.0 CPM (等待动作...)', 
                    fontsize=16, fontweight='bold', ha='center', color='darkred')
text_speech = fig.text(0.5, 0.90, '说话/非咀嚼干扰: 未触发',
                       fontsize=12, fontweight='bold', ha='center', color='gray')

line_hp, = ax1.plot(data_hp, color='gray', label='Vibration (HPF)')
ax1.set_ylim(-150, 150)
ax1.set_title('Sensor Vibration Signal')
ax1.set_ylabel('Amplitude')
ax1.legend(loc='upper right')
ax1.grid(True, linestyle='--', alpha=0.5)

line_score, = ax2.plot(data_score, color='blue', label='Chew Score')
line_thresh, = ax2.plot(data_thresh, color='red', linestyle='--', label='Threshold')
line_event, = ax2.plot(data_event, color='green', linewidth=2, label='Chew Event')
line_speech, = ax2.plot(data_speech, color='orange', linewidth=2, label='Speech / Non-chew')
ax2.set_ylim(-10, 120)
ax2.set_title('Detection Algorithm')
ax2.set_xlabel('Time (Frames)')
ax2.set_ylabel('Score / Event')
ax2.legend(loc='upper right')
ax2.grid(True, linestyle='--', alpha=0.5)

# --- 3. 按钮与交互逻辑 ---
ax_start = plt.axes([0.3, 0.05, 0.15, 0.075])
ax_stop = plt.axes([0.55, 0.05, 0.15, 0.075])

btn_start = Button(ax_start, 'Start Recording', color='lightgoldenrodyellow', hovercolor='0.975')
btn_stop = Button(ax_stop, 'Stop Recording', color='lightsalmon', hovercolor='red')

def start_record(event):
    global is_recording, csv_file, csv_writer, record_start_time
    if not is_recording:
        current_time_str = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"Trial_Data_{current_time_str}.csv"
        
        csv_file = open(filename, mode='w', newline='')
        csv_writer = csv.writer(csv_file)
        # 表头增加了 Frequency(CPM) 列
        csv_writer.writerow(["Time(s)", "HPF_Vibration", "Chew_Score", "Dynamic_Threshold", "Event_Trigger", "Speech_or_NonChew", "Frequency(CPM)"])
        
        record_start_time = time.time()
        is_recording = True
        
        btn_start.color = 'lightgreen'
        btn_start.label.set_text('Recording...')
        plt.draw()
        print(f"\n🔴 开始录制！数据正在写入: {filename}")

def stop_record(event):
    global is_recording, csv_file, csv_writer
    if is_recording:
        is_recording = False
        if csv_file is not None:
            csv_file.close()
            csv_file = None
            csv_writer = None
            
        btn_start.color = 'lightgoldenrodyellow'
        btn_start.label.set_text('Start Recording')
        plt.draw()
        print("⏹️ 录制已停止，文件已安全保存。")

btn_start.on_clicked(start_record)
btn_stop.on_clicked(stop_record)

# --- 4. 动画更新函数 ---
def update(frame):
    # 更新波形线
    line_hp.set_ydata(data_hp)
    line_score.set_ydata(data_score)
    line_thresh.set_ydata(data_thresh)
    line_event.set_ydata(data_event)
    line_speech.set_ydata(data_speech)
    
    # 动态更新顶部的频率文字
    if current_cpm > 0:
        text_cpm.set_text(f'实时咀嚼频率: {current_cpm:.1f} CPM')
        text_cpm.set_color('darkgreen')
    else:
        text_cpm.set_text('咀嚼频率: 0.0 CPM (停止或等待)')
        text_cpm.set_color('darkred')

    if time.time() - last_speech_time < 1.0:
        text_speech.set_text('说话/非咀嚼干扰: 检测到传感器响应')
        text_speech.set_color('darkorange')
    else:
        text_speech.set_text('说话/非咀嚼干扰: 未触发')
        text_speech.set_color('gray')
        
    return line_hp, line_score, line_thresh, line_event, line_speech, text_cpm, text_speech

ani = animation.FuncAnimation(fig, update, interval=30, blit=False, cache_frame_data=False)

try:
    plt.show() 
except KeyboardInterrupt:
    pass
finally:
    is_running = False
    if is_recording and csv_file is not None:
        csv_file.close()
    print("\n程序已安全退出。")