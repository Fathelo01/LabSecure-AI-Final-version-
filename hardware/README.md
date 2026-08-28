# 🔌 LabSecure AI v2 — IoT Edge Hardware & Door Actuator

This directory contains the edge firmware and wiring documentation for the **Raspberry Pi Pico W** physical door lock actuator.

---

## 🛠️ Hardware Requirements

1. **Raspberry Pi Pico W** (with MicroPython firmware installed).
2. **SG90 or MG996R Servo Motor** (5V PWM controlled door lock latch).
3. **3× Jumper Wires** (Female-to-Male or Female-to-Female depending on header).
4. **Micro-USB Cable & 5V Power Supply**.

---

## 📌 Wiring Diagram & Pinout

```
+-------------------------------------------------------------+
|                     Raspberry Pi Pico W                     |
|                                                             |
|   [Pin 40] VBUS (5V DC) -------> Servo Red (Power / VCC)    |
|   [Pin 38] GND (Ground) -------> Servo Brown/Black (GND)    |
|   [Pin 20] GP15 (PWM)   -------> Servo Orange/Yellow (PWM)  |
+-------------------------------------------------------------+
```

| Servo Wire Color | Signal Type | Raspberry Pi Pico W Pin | Pin Physical Number |
| :--- | :--- | :--- | :---: |
| 🔴 **Red** | Power (5V) | `VBUS` (or external 5V) | **Pin 40** |
| ⚫ **Brown / Black** | Ground | `GND` | **Pin 38** |
| 🟡 **Orange / Yellow** | PWM Signal | `GP15` | **Pin 20** |

---

## ⚙️ Configuration & Deployment

1. Open [`hardware/pico_servo_control.py`](file:///Users/fabricethenorlouis/.gemini/antigravity-ide/scratch/LABSECURE-LATEST/hardware/pico_servo_control.py) in **Thonny IDE** or your favorite MicroPython editor.
2. Update the network and server settings:
   ```python
   WIFI_SSID = "YOUR_WIFI_SSID"
   WIFI_PASSWORD = "YOUR_WIFI_PASSWORD"
   BACKEND_URL = "http://192.168.1.100:8000"  # Your LabSecure AI Server LAN IP
   PICO_API_KEY = "secret_pico_key"           # Optional: matches PICO_API_KEY on server
   ```
3. Save the script as `main.py` onto the Raspberry Pi Pico W root filesystem so it executes automatically upon boot.

---

## 🔒 Security & Emergency Lockdown

* **IoT API Key Protection**: Sends `X-Pico-Key` header on every state poll (`/api/doors/hardware/state`).
* **Emergency Lockdown Override**: If an emergency lockdown is activated on the dashboard, the Pico W immediately re-asserts the physical lock position regardless of scheduled access.
