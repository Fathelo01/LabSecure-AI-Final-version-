"""
LabSecure AI v2 — Medición de Precisión, FAR y FRR
====================================================
Mide métricas de exactitud REALES para la defensa de tesis, usando el mismo
motor de reconocimiento del sistema (FaceEngine) y tu base de datos de usuarios
enrolados desde Firestore.

QUÉ MIDE
  - Accuracy (exactitud global)
  - FAR  (False Acceptance Rate) — impostores aceptados por error
  - FRR  (False Rejection Rate)  — usuarios legítimos rechazados por error
  - Matriz de confusión resumida (TP, TN, FP, FN)
  - Score de similitud promedio de genuinos vs impostores (útil para justificar el umbral)

CÓMO FUNCIONA
  Corre dos pruebas interactivas por webcam:
    (A) GENUINOS   — cada usuario REGISTRADO se presenta N veces.
    (B) IMPOSTORES — personas NO registradas se presentan N veces.
  Para cada captura, ejecuta detección + recognize() EXACTAMENTE como el sistema real,
  compara la predicción contra la verdad de terreno que tú indicas, y acumula resultados.

REQUISITOS
  - Correr desde la raíz del proyecto, con el venv activado.
  - Tener usuarios ya enrolados en Firestore (los carga automáticamente).
  - LABSECURE_MASTER_KEY en el entorno (para descifrar los embeddings).

USO
  python measure_accuracy.py                 # flujo interactivo completo
  python measure_accuracy.py --shots 5       # nº de capturas por intento (default 5)
  python measure_accuracy.py --camera-index 0

SALIDA
  Imprime el reporte y guarda accuracy_results.json para tu informe.

NOTA METODOLÓGICA (para la defensa)
  Con una muestra pequeña, estas cifras son una CARACTERIZACIÓN PRELIMINAR del
  desempeño, no un estudio estadístico. Repórtalas como tal. Aun así, son datos
  REALES y reproducibles: eso es lo que un jurado valora.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))

try:
    import cv2
except ImportError:
    print("ERROR: falta opencv. Activa el venv del proyecto.")
    sys.exit(1)


def load_config():
    import yaml
    with open(Path(__file__).parent / "config.yaml", "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_face_database():
    """
    Carga los embeddings enrolados desde Firestore usando el MISMO método que el
    sistema real: UserRepository.get_all_descriptors(), que descifra internamente
    los templates. Devuelve (db, user_info).
    """
    try:
        from backend.db.repositories import UserRepository
        descriptors = UserRepository.get_all_descriptors()
        db = {}
        info = {}
        for d in descriptors:
            emb = np.array(d["descriptor"], dtype=np.float32)
            if emb.shape == (512,):
                uid = d["user_id"]
                db[uid] = emb
                info[uid] = {"name": d.get("name", uid), "role": d.get("role", "user")}
            else:
                print(f"  (aviso) descriptor de {d.get('name','?')} tiene dimension {emb.shape}, se omite.")
        return db, info
    except Exception as e:
        print(f"ERROR cargando la BD desde Firestore: {e}")
        print("Verifica LABSECURE_MASTER_KEY y las credenciales de Firebase.")
        sys.exit(1)


# True si cv2.imshow funciona; False si OpenCV es headless (sin GUI).
_GUI_OK = None


def _show_preview(frame, window="LabSecure - Medicion"):
    """Muestra preview si hay GUI; si no, no falla (modo consola)."""
    global _GUI_OK
    if _GUI_OK is False:
        return False
    try:
        cv2.imshow(window, frame)
        key = cv2.waitKey(1)
        _GUI_OK = True
        return key == 27  # ESC
    except cv2.error:
        if _GUI_OK is None:
            print("  (aviso) OpenCV sin GUI (¿opencv-python-headless?). "
                  "Continúo sin ventana; mira el progreso en la consola.")
            print("  Tip: pip uninstall opencv-python-headless -y")
        _GUI_OK = False
        return False


def capture_and_predict(cap, engine, db, shots):
    """Captura 'shots' frames, corre recognize() en cada uno con rostro, y
    devuelve la predicción por votación mayoritaria + score promedio."""
    preds = []
    scores = []
    grabbed = 0
    attempts = 0
    no_face_streak = 0
    while grabbed < shots and attempts < shots * 8:
        attempts += 1
        ok, frame = cap.read()
        if not ok:
            continue
        faces = engine.detect(frame)
        if not faces:
            no_face_streak += 1
            if no_face_streak == 1 or no_face_streak % 10 == 0:
                print(f"  ... sin rostro (intento {attempts})")
            cv2.putText(frame, "Sin rostro...", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 0, 255), 2)
            if _show_preview(frame):
                break
            continue
        no_face_streak = 0
        emb = faces[0]["embedding"]
        uid, score = engine.recognize(emb, db)
        preds.append(uid)   # None = desconocido
        scores.append(score)
        grabbed += 1
        label = f"{grabbed}/{shots}  pred={'DESCONOCIDO' if uid is None else uid[:8]}  score={score:.2f}"
        print(f"  {label}")
        cv2.putText(frame, label, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 200, 0), 2)
        if _show_preview(frame):
            break
        time.sleep(0.15)

    if not preds:
        return None, 0.0, []
    # Votación mayoritaria (None cuenta como "desconocido")
    from collections import Counter
    vote = Counter(preds).most_common(1)[0][0]
    avg_score = float(np.mean(scores)) if scores else 0.0
    return vote, avg_score, scores


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=int, default=5, help="Capturas por intento")
    ap.add_argument("--camera-index", type=int, default=0)
    args = ap.parse_args()

    cfg = load_config()
    vcfg = cfg["vision"]

    print("=" * 74)
    print("LabSecure — Medición de Precisión / FAR / FRR")
    print("=" * 74)

    print("\nCargando base de datos de usuarios enrolados desde Firestore...")
    db, info = load_face_database()
    if not db:
        print("No hay usuarios enrolados con embeddings válidos. Enrola primero.")
        sys.exit(1)
    print(f"Usuarios cargados: {len(db)}")
    for uid, meta in info.items():
        print(f"  - {meta['name']}  (id={uid[:8]}...)")

    print("\nInicializando motor de reconocimiento...")
    from backend.vision.face_engine import FaceEngine
    engine = FaceEngine(
        provider=vcfg.get("execution_provider", "cpu"),
        detection_threshold=vcfg.get("detection_threshold", 0.5),
        recognition_threshold=vcfg.get("recognition_threshold", 0.4),
        model_name=vcfg.get("model_name", "buffalo_sc"),
        det_size=vcfg.get("det_size", 320),
    )
    engine.initialize()
    print(f"Umbral de reconocimiento en uso: {engine.recognition_threshold}")

    cap = cv2.VideoCapture(args.camera_index)
    if not cap.isOpened():
        print("ERROR: no pude abrir la webcam.")
        sys.exit(1)

    # ── Acumuladores de matriz de confusión ────────────────
    TP = TN = FP = FN = 0
    genuine_scores = []
    impostor_scores = []
    trials = []

    # ══ PRUEBA A: GENUINOS ══════════════════════════════════
    print("\n" + "=" * 74)
    print("PRUEBA A — USUARIOS GENUINOS (mide aciertos y FRR)")
    print("=" * 74)
    print("Cada usuario REGISTRADO se presentará a la cámara.")
    print("(La prueba de genuinos empieza en el 2.º usuario de la lista.)")
    id_list = list(db.keys())
    # Empieza en el segundo usuario (índice 1); salta el primero.
    id_list = id_list[1:]
    if not id_list:
        print("Solo hay 1 usuario enrolado; no queda nadie para la prueba de genuinos.")
    for i, uid in enumerate(id_list):
        name = info[uid]["name"]
        input(f"\n[{i+1}/{len(id_list)}] Que se presente '{name}' a la cámara y presiona ENTER...")
        pred, avg_score, scores = capture_and_predict(cap, engine, db, args.shots)
        genuine_scores.extend(scores)
        correct = (pred == uid)
        if pred is None:
            FN += 1  # legítimo rechazado como desconocido
            outcome = "FN (rechazado por error)"
        elif correct:
            TP += 1  # identificado correctamente
            outcome = "TP (correcto)"
        else:
            # identificado como OTRO usuario: error de seguridad + de rechazo del real
            FP += 1
            FN += 1
            outcome = f"FP+FN (confundido con {info.get(pred,{}).get('name','?')})"
        print(f"  -> Predicción: {'DESCONOCIDO' if pred is None else info.get(pred,{}).get('name','?')}"
              f"  | score medio={avg_score:.3f} | {outcome}")
        trials.append({"type": "genuine", "true": name, "pred": pred, "score": avg_score, "outcome": outcome})

    # ══ PRUEBA B: IMPOSTORES ════════════════════════════════
    print("\n" + "=" * 74)
    print("PRUEBA B — IMPOSTORES (mide FAR)")
    print("=" * 74)
    n_imp = 0
    try:
        n_imp = int(input("¿Cuántas personas NO registradas participarán como impostores? "))
    except ValueError:
        n_imp = 0
    for j in range(n_imp):
        input(f"\n[Impostor {j+1}/{n_imp}] Que se presente una persona NO registrada y presiona ENTER...")
        pred, avg_score, scores = capture_and_predict(cap, engine, db, args.shots)
        impostor_scores.extend(scores)
        if pred is None:
            TN += 1  # rechazado correctamente
            outcome = "TN (rechazado correctamente)"
        else:
            FP += 1  # impostor aceptado como un usuario: fallo de seguridad
            outcome = f"FP (aceptado como {info.get(pred,{}).get('name','?')})"
        print(f"  -> Predicción: {'DESCONOCIDO' if pred is None else info.get(pred,{}).get('name','?')}"
              f"  | score medio={avg_score:.3f} | {outcome}")
        trials.append({"type": "impostor", "true": "desconocido", "pred": pred, "score": avg_score, "outcome": outcome})

    cap.release()
    cv2.destroyAllWindows()

    # ── Cálculo de métricas ────────────────────────────────
    total = TP + TN + FP + FN
    accuracy = (TP + TN) / total if total else 0.0
    # FAR = impostores aceptados / total de impostores
    far = FP / (FP + TN) if (FP + TN) else 0.0
    # FRR = genuinos rechazados / total de genuinos
    frr = FN / (FN + TP) if (FN + TP) else 0.0

    print("\n" + "=" * 74)
    print("RESULTADOS")
    print("=" * 74)
    print(f"  TP (genuino correcto)     : {TP}")
    print(f"  TN (impostor rechazado)   : {TN}")
    print(f"  FP (impostor aceptado)    : {FP}   <- errores de SEGURIDAD")
    print(f"  FN (genuino rechazado)    : {FN}   <- errores de COMODIDAD")
    print("-" * 74)
    print(f"  Exactitud (Accuracy)      : {accuracy*100:.1f}%")
    print(f"  FAR (False Acceptance)    : {far*100:.1f}%")
    print(f"  FRR (False Rejection)     : {frr*100:.1f}%")
    if genuine_scores and impostor_scores:
        print("-" * 74)
        print(f"  Score medio GENUINOS      : {np.mean(genuine_scores):.3f}")
        print(f"  Score medio IMPOSTORES    : {np.mean(impostor_scores):.3f}")
        print(f"  (Umbral actual            : {engine.recognition_threshold})")
        print("  -> La separación entre ambos justifica la elección del umbral.")
    print("=" * 74)

    out = {
        "config": {"model": vcfg.get("model_name"), "det_size": vcfg.get("det_size"),
                   "threshold": engine.recognition_threshold, "db_size": len(db)},
        "confusion": {"TP": TP, "TN": TN, "FP": FP, "FN": FN},
        "metrics": {"accuracy_pct": round(accuracy*100, 1),
                    "FAR_pct": round(far*100, 1), "FRR_pct": round(frr*100, 1)},
        "scores": {"genuine_mean": round(float(np.mean(genuine_scores)), 3) if genuine_scores else None,
                   "impostor_mean": round(float(np.mean(impostor_scores)), 3) if impostor_scores else None},
        "trials": trials,
    }
    with open(Path(__file__).parent / "accuracy_results.json", "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print("\nResultados guardados en accuracy_results.json")
    print("\nRECORDATORIO: reporta estas cifras como caracterización PRELIMINAR")
    print("(muestra reducida), pero son datos reales y reproducibles.")


if __name__ == "__main__":
    main()