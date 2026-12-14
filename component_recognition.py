
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image


# ============================================================
# PATHS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

MODEL_PATH = BASE_DIR / "ai_models" / "component_classifier.onnx"
LABELS_PATH = BASE_DIR / "ai_models" / "class_names.json"


# ============================================================
# MODEL SETTINGS
# ============================================================

IMAGE_SIZE = (224, 224)
# Minimum confidence required to accept a prediction
MIN_CONFIDENCE = 70.0

# The model's 18 supported classes, in training order
EXPECTED_CLASS_NAMES = [
    "Charger",
    "DC Power Supply",
    "Digital Multimeter",
    "Digital Trainer",
    "Diode",
    "Electrolytic Capacitor",
    "Fuse",
    "Integrated Circuit",
    "LED",
    "Microprocessor",
    "Oscilloscope",
    "Potentiometer",
    "Relay",
    "Relay Module",
    "Rheostat",
    "Solenoid",
    "Transformer",
    "Transistor"
]

IMAGENET_MEAN = np.array(
    [0.485, 0.456, 0.406],
    dtype=np.float32
).reshape(1, 3, 1, 1)

IMAGENET_STD = np.array(
    [0.229, 0.224, 0.225],
    dtype=np.float32
).reshape(1, 3, 1, 1)


# ============================================================
# CLASS CATEGORY MAPPING
# ============================================================

CATEGORY_MAPPING = {
    # Electrical Equipment
    "Digital Multimeter": (
        "Electrical Equipment",
        "Measuring Instruments"
    ),
    "Oscilloscope": (
        "Electrical Equipment",
        "Measuring Instruments"
    ),
    "Charger": (
        "Electrical Equipment",
        "Power Supply and Conversion"
    ),
    "DC Power Supply": (
        "Electrical Equipment",
        "Power Supply and Conversion"
    ),
    "Digital Trainer": (
        "Electrical Equipment",
        "Training Equipment"
    ),

    # Electronic Components - Active
    "Diode": (
        "Electronic Components",
        "Active Components"
    ),
    "Integrated Circuit": (
        "Electronic Components",
        "Active Components"
    ),
    "LED": (
        "Electronic Components",
        "Active Components"
    ),
    "Microprocessor": (
        "Electronic Components",
        "Active Components"
    ),
    "Transistor": (
        "Electronic Components",
        "Active Components"
    ),

    # Electronic Components - Electromechanical
    "Relay": (
        "Electronic Components",
        "Electromechanical Components"
    ),
    "Relay Module": (
        "Electronic Components",
        "Electromechanical Components"
    ),
    "Solenoid": (
        "Electronic Components",
        "Electromechanical Components"
    ),

    # Electronic Components - Passive
    "Electrolytic Capacitor": (
        "Electronic Components",
        "Passive Components"
    ),
    "Fuse": (
        "Electronic Components",
        "Passive Components"
    ),
    "Potentiometer": (
        "Electronic Components",
        "Passive Components"
    ),
    "Rheostat": (
        "Electronic Components",
        "Passive Components"
    ),
    "Transformer": (
        "Electronic Components",
        "Passive Components"
    ),
}


# ============================================================
# LOAD MODEL AND LABELS
# ============================================================

_session = None
_class_names = None


def load_model():
    global _session, _class_names

    if _session is not None:
        return _session

    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            f"ONNX model not found: {MODEL_PATH}"
        )

    if not LABELS_PATH.exists():
        raise FileNotFoundError(
            f"Class labels not found: {LABELS_PATH}"
        )

    with open(LABELS_PATH, "r", encoding="utf-8") as file:
        _class_names = json.load(file)

        if not isinstance(_class_names, list):
         raise ValueError("class_names.json must contain a list.")

    if _class_names != EXPECTED_CLASS_NAMES:
        raise ValueError(
            "Class labels do not match the model's 18 trained classes "
            "or their original training order."
        )

    _session = ort.InferenceSession(
        str(MODEL_PATH),
        providers=["CPUExecutionProvider"]
    )

    return _session


# ============================================================
# IMAGE PREPROCESSING
# ============================================================

def preprocess_image(image):
    """
    Prepare one image using the same preprocessing
    used during MobileNetV2 training.
    """

    if not isinstance(image, Image.Image):
        image = Image.open(image)

    image = image.convert("RGB")

    image = image.resize(
        IMAGE_SIZE,
        Image.Resampling.BILINEAR
    )

    image_array = np.asarray(
        image,
        dtype=np.float32
    ) / 255.0

    # HWC -> CHW
    image_array = np.transpose(
        image_array,
        (2, 0, 1)
    )

    # Add batch dimension: CHW -> NCHW
    image_array = np.expand_dims(
        image_array,
        axis=0
    )

    # ImageNet normalization
    image_array = (
        image_array - IMAGENET_MEAN
    ) / IMAGENET_STD

    return image_array.astype(np.float32)


# ============================================================
# SOFTMAX
# ============================================================

def calculate_softmax(logits):
    logits = logits - np.max(logits, axis=1, keepdims=True)

    probabilities = np.exp(logits)

    probabilities = probabilities / np.sum(
        probabilities,
        axis=1,
        keepdims=True
    )

    return probabilities


# ============================================================
# RESTRICTED IMAGE RECOGNITION
# ============================================================

def predict_image(image):
    """
    Predict only one of the model's 18 trained classes.

    Reject predictions below MIN_CONFIDENCE.
    Return only the highest-scoring class.
    """

    session = load_model()

    input_data = preprocess_image(image)

    input_name = session.get_inputs()[0].name

    output = session.run(
        None,
        {input_name: input_data}
    )

    logits = output[0]

    probabilities = calculate_softmax(logits)[0]

    if len(probabilities) != len(_class_names):
        raise ValueError(
            "The model output count does not match class_names.json."
        )

    # Select only the highest-scoring class
    predicted_index = int(np.argmax(probabilities))

    predicted_class = _class_names[predicted_index]

    confidence = float(
        probabilities[predicted_index]
    ) * 100

    # Reject low-confidence predictions
    if confidence < MIN_CONFIDENCE:
        return {
            "accepted": False,
            "message": (
                "Image not recognized. Please upload a supported "
                "laboratory equipment or electronic component image."
            ),
            "confidence": round(confidence, 2)
        }

    if predicted_class not in CATEGORY_MAPPING:
        raise ValueError(
            f"Category mapping is missing for: {predicted_class}"
        )

    main_category, subcategory = CATEGORY_MAPPING[
        predicted_class
    ]

    # Return only the single highest-scoring prediction
    return {
        "accepted": True,
        "predicted_class": predicted_class,
        "main_category": main_category,
        "subcategory": subcategory,
        "confidence": round(confidence, 2)
    }
