#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Smart Home System - FINAL PRECISION + MANUAL CALIBRATION
- Includes 'Manual Homing' at startup to set perfect Zero.
- Precision Tracker: 60-degree limit (666 Steps).
- Fixed Curtain: Sensitivity 120.
"""

import os
import cv2
import time
import threading
import numpy as np
import face_recognition
from flask import Flask, Response, render_template_string
import lgpio
import subprocess
import sys

# ================================
# GPIO Setup
# ================================
CHIP = 0
h = lgpio.gpiochip_open(CHIP)

STEPPER_SUN_PINS = [5,6,13,19]
STEPPER_CURTAIN_PINS = [12,16,20,21]
SERVO_PIN = 18

for p in STEPPER_SUN_PINS + STEPPER_CURTAIN_PINS + [SERVO_PIN]:
    lgpio.gpio_claim_output(h,p)

# ================================
# Stepper motor Logic
# ================================
HALF_STEP_SEQ = [
    [1,0,0,0],[1,1,0,0],[0,1,0,0],[0,1,1,0],
    [0,0,1,0],[0,0,1,1],[0,0,0,1],[1,0,0,1]
]

def stepper_move(pins, steps, direction=1, delay=0.002):
    idx = 0 if direction==1 else len(HALF_STEP_SEQ)-1
    for _ in range(steps):
        for i in range(4):
            lgpio.gpio_write(h,pins[i],HALF_STEP_SEQ[idx][i])
        idx = (idx + direction)%len(HALF_STEP_SEQ)
        time.sleep(delay)
    # Turn off pins to save power
    for p in pins:
        lgpio.gpio_write(h,p,0)

def curtain_open():
    print("[CURTAIN] Opening...")
    stepper_move(STEPPER_CURTAIN_PINS, 6500, direction=2)

def curtain_close():
    print("[CURTAIN] Closing...")
    stepper_move(STEPPER_CURTAIN_PINS, 6500, direction=-2)

# ================================
# CALIBRATION FUNCTION (New)
# ================================
def calibration_loop():
    print("\n========================================")
    print("   🌞 MANUAL SUN TRACKER CALIBRATION 🌞   ")
    print("========================================")
    print("Use keys to move panel to the START (East) position:")
    print("  'a' = Move Left (West) small")
    print("  'd' = Move Right (East) small")
    print("  'A' = Move Left BIG")
    print("  'D' = Move Right BIG")
    print("  'q' = CONFIRM ZERO & START SYSTEM")
    print("========================================\n")

    # We need a way to read single keys without hitting enter (optional, but input() is easier for now)
    while True:
        cmd = input("Command (a/d/q) > ").strip()

        if cmd == 'a':
            stepper_move(STEPPER_SUN_PINS, 10, direction=1)
        elif cmd == 'd':
            stepper_move(STEPPER_SUN_PINS, 10, direction=-1)
        elif cmd == 'A':
            stepper_move(STEPPER_SUN_PINS, 100, direction=1)
        elif cmd == 'D':
            stepper_move(STEPPER_SUN_PINS, 100, direction=-1)
        elif cmd == 'q':
            print("\n[INFO] Zero Position Set. Starting Automation...\n")
            break
        else:
            print("Invalid key.")

# ================================
# Sun Tracker (60-Degree Precision Mode)
# ================================
MAX_STEP = 666
current_sun_steps = 0

def sun_tracker_adjust(frame, return_to_center=True):
    global current_sun_steps

    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)

    # Sensitivity 120 (Good for Curtain & Tracker)
    lower_orange = np.array([5, 120, 120])
    upper_orange = np.array([25, 255, 255])

    mask = cv2.inRange(hsv, lower_orange, upper_orange)
    mask = cv2.erode(mask, None, iterations=2)
    mask = cv2.dilate(mask, None, iterations=2)

    contours, _ = cv2.findContours(mask, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)

    sun_found = False
    target_steps = current_sun_steps

    if contours:
        c = max(contours, key=cv2.contourArea)
        if cv2.contourArea(c) > 500:
            sun_found = True
            (x, y, w, h) = cv2.boundingRect(c)
            cx = x + w // 2

            # --- PROPORTIONAL LOGIC ---
            img_width = frame.shape[1]

            # Map Pixel 0-640 -> Steps 0-666
            ratio = cx / img_width
            target_steps = int(ratio * MAX_STEP)

    if not sun_found:
        if return_to_center:
            target_steps = 333 # Return to Center of View
        else:
            return

    # --- MOTOR MOVEMENT ---
    diff = target_steps - current_sun_steps

    if abs(diff) < 10:
        return

    direction = 1 if diff > 0 else -1
    step_magnitude = min(abs(diff), 50)

    stepper_move(STEPPER_SUN_PINS, step_magnitude, direction)
    current_sun_steps += (step_magnitude * direction)

# ================================
# Servo MG90S (Door)
# ================================
def servo_pulse(pin, angle, pulses=15):
    duty = (angle / 18.0) + 2.0
    t_on = duty / 100.0 * 0.02
    for _ in range(pulses):
        lgpio.gpio_write(h,pin,1)
        time.sleep(t_on)
        lgpio.gpio_write(h,pin,0)
        time.sleep(0.02 - t_on)

def door_open_action():
    for a in range(100,5,-5):
        servo_pulse(SERVO_PIN,a,1)
    print("[DOOR] Opened")

def door_close_action():
    for a in range(0,101,5):
        servo_pulse(SERVO_PIN,a,1)
    print("[DOOR] Closed")

# ================================
# Face Recognition Setup
# ================================
KNOWN_FACES_DIR = "/home/homeid/face_env/known_faces"
known_encodings=[]
known_names=[]

def load_faces():
    print("[INFO] Loading known faces...")
    if not os.path.isdir(KNOWN_FACES_DIR):
        print(f"[WARN] Known faces dir not found: {KNOWN_FACES_DIR}")
        return
    for person in os.listdir(KNOWN_FACES_DIR):
        person_dir = os.path.join(KNOWN_FACES_DIR, person)
        if not os.path.isdir(person_dir):
            continue
        for fn in os.listdir(person_dir):
            path = os.path.join(person_dir, fn)
            try:
                img = face_recognition.load_image_file(path)
                encs = face_recognition.face_encodings(img)
                if encs:
                    known_encodings.append(encs[0])
                    known_names.append(person)
            except Exception as e:
                pass
    print(f"[INFO] Total known faces: {len(known_encodings)}")

# ================================
# Shared State & Auto-Close
# ================================
shared = {
    "door":"closed",
    "curtain":"closed",
    "last_face_name":"",
    "sun_detected":False,
    "face_frame":None,
    "sun_frame":None
}
state_lock = threading.Lock()

last_known_face_time = 0
last_sun_seen_time = 0
DOOR_TIMEOUT = 5
CURTAIN_TIMEOUT = 10

def auto_close_monitor():
    global last_known_face_time,last_sun_seen_time
    while True:
        now = time.time()
        with state_lock:
            # Door
            if shared["door"]=="open" and now - last_known_face_time > DOOR_TIMEOUT:
                door_close_action()
                shared["door"]="closed"
                shared["last_face_name"] = ""

            # Curtain Auto-Close
            if shared["curtain"]=="open" and (not shared["sun_detected"]) and now - last_sun_seen_time > CURTAIN_TIMEOUT:
                curtain_close()
                shared["curtain"]="closed"
        time.sleep(0.5)

# ================================
# Camera Thread
# ================================
def rpicam_capture(cmd_list,key,stop_event):
    global last_known_face_time,last_sun_seen_time
    proc = subprocess.Popen(cmd_list,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    data = b""
    frame_count = 0
    last_labels = []
    try:
        while not stop_event.is_set():
            chunk = proc.stdout.read(4096)
            if not chunk: break
            data += chunk
            while True:
                start = data.find(b'\xff\xd8')
                end = data.find(b'\xff\xd9')
                if start!=-1 and end!=-1 and end>start:
                    jpg = data[start:end+2]
                    data = data[end+2:]
                    frame = cv2.imdecode(np.frombuffer(jpg,np.uint8),cv2.IMREAD_COLOR)
                    if frame is None: continue

                    # --- Face Logic ---
                    if key=="face_frame":
                        frame_count+=1
                        if frame_count % 3 ==0:
                            small = cv2.resize(frame,(0,0),fx=0.25,fy=0.25)
                            rgb_small = cv2.cvtColor(small,cv2.COLOR_BGR2RGB)
                            locs_small = face_recognition.face_locations(rgb_small,model="hog")
                            encs = face_recognition.face_encodings(rgb_small,locs_small)
                            new_labels = []
                            for (t,r,b,l),enc in zip(locs_small,encs):
                                matches = face_recognition.compare_faces(known_encodings,enc,tolerance=0.38)
                                name = "Unknown"
                                if True in matches:
                                    best_idx = matches.index(True)
                                    name = known_names[best_idx]
                                    last_known_face_time = time.time()
                                    with state_lock:
                                        if shared["door"] != "open":
                                            door_open_action()
                                        shared["door"] = "open"
                                        shared["last_face_name"] = name
                                else:
                                    with state_lock:
                                        shared["last_face_name"] = "Unknown"
                                new_labels.append((t*4,r*4,b*4,l*4,name))
                            last_labels = new_labels if new_labels else last_labels
                        for (t,r,b,l,name) in last_labels:
                            cv2.rectangle(frame,(l,t),(r,b),(0,255,0),2)
                            (tw,th),_ = cv2.getTextSize(name,cv2.FONT_HERSHEY_SIMPLEX,0.6,1)
                            cv2.rectangle(frame,(l,max(0,t-th-10)),(l+tw+10,t),(0,255,0),cv2.FILLED)
                            cv2.putText(frame,name,(l+5,t-5 if t-5>0 else t+15),cv2.FONT_HERSHEY_SIMPLEX,0.6,(0,0,0),1)

                    # --- Sun & Curtain Logic ---
                    else:
                        hsv = cv2.cvtColor(frame,cv2.COLOR_BGR2HSV)
                        mask = cv2.inRange(hsv,(5,120,120),(25,255,255))
                        cnts,_ = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)

                        sun_found=False
                        if cnts:
                            c = max(cnts,key=cv2.contourArea)
                            if cv2.contourArea(c)>500:
                                x,y,w,h = cv2.boundingRect(c)
                                cv2.rectangle(frame,(x,y),(x+w,y+h),(0,255,255),2)
                                sun_found=True
                                last_sun_seen_time = time.time()
                                sun_tracker_adjust(frame)

                        with state_lock:
                            shared["sun_detected"] = sun_found
                            if sun_found and shared["curtain"] != "open":
                                print("[INFO] Sun Found! Opening Curtain...")
                                curtain_open()
                                shared["curtain"] = "open"

                    with state_lock:
                        shared[key]=frame.copy()
                else:
                    break
    finally:
        try: proc.terminate()
        except: pass

# ================================
# Flask Dashboard
# ================================
app = Flask(__name__)
HTML="""
<html>
<body style="background:black;color:white;text-align:center;">
<h2>🏠 Smart Home Dashboard</h2>
<div style="display:flex;justify-content:space-around;">
<div><h3>Face Cam</h3><img src="/face_feed" width="480"></div>
<div><h3>Sun Cam</h3><img src="/sun_feed" width="480"></div>
</div>
<hr>
<h4>Door: {{door}} | Curtain: {{curtain}} | Sun: {{sun}}</h4>
</body>
</html>
"""

@app.route("/")
def index():
    with state_lock:
        door_label = shared["door"]
        if door_label == "open" and shared.get("last_face_name"):
            door_label = f"open for '{shared.get('last_face_name')}'"
        curtain = shared["curtain"]
        sun = "Yes" if shared["sun_detected"] else "No"
    return render_template_string(HTML,door=door_label,curtain=curtain,sun=sun)

def mjpeg_gen(key):
    while True:
        with state_lock:
            frame=shared.get(key)
        if frame is None:
            blank=np.zeros((480,640,3),dtype=np.uint8)
            _,jpg=cv2.imencode('.jpg',blank)
        else:
            _,jpg=cv2.imencode('.jpg',frame)
        yield(b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'+jpg.tobytes()+b'\r\n')
        time.sleep(0.05)

@app.route("/face_feed")
def face_feed():
    return Response(mjpeg_gen("face_frame"),mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route("/sun_feed")
def sun_feed():
    return Response(mjpeg_gen("sun_frame"),mimetype='multipart/x-mixed-replace; boundary=frame')

# ================================
# Main
# ================================
if __name__=="__main__":
    load_faces()

    # 1. MANUAL CALIBRATION LOOP (Moves Motor with Keyboard)
    calibration_loop()

    # 2. Init State (Zero is now set)
    with state_lock:
        shared["door"]="closed"
        shared["curtain"]="closed"
        shared["sun_detected"]=False
        shared["last_face_name"] = "Unknown"

    stop_event=threading.Event()

    face_cmd=["rpicam-vid","--camera","0","-t","0","-n","--codec","mjpeg","--width","720","--height","720","--framerate","30","-o","-"]
    sun_cmd=["rpicam-vid","--camera","1","-t","0","-n","--codec","mjpeg","--width","640","--height","480","--framerate","10","-o","-"]

    threading.Thread(target=auto_close_monitor,daemon=True).start()
    tf=threading.Thread(target=rpicam_capture,args=(face_cmd,"face_frame",stop_event),daemon=True)
    ts=threading.Thread(target=rpicam_capture,args=(sun_cmd,"sun_frame",stop_event),daemon=True)
    tf.start(); ts.start()

    try:
        app.run(host="0.0.0.0",port=5000,debug=False)
    except KeyboardInterrupt:
        print("[EXIT]")
    finally:
        stop_event.set()
        try: lgpio.gpiochip_close(h)
        except: pass