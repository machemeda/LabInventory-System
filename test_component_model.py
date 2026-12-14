
import json
import numpy as np
import onnxruntime as ort
from PIL import Image

# Model and label paths
MODEL_PATH = r"C:\Users\marsi\Downloads\component_classifier.onnx"
LABELS_PATH = r"C:\Users\marsi\Downloads\class_names.json"

# Test image
IMAGE_PATH = r"C:\Users\marsi\OneDrive\Desktop\Laboratory_AI_Dataset\raw\Electrical Equipment\Measuring Instruments\Digital Multimeter\Deteksi_v1_frame_0335_jpg.rf.65f608ef285972ac8d8c61499d32f844_object001.jpg"

# Exact normalization from your PyTorch notebook
MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)


def main():
    print("=" * 60)
    print("LABINVENTORY ONNX PREDICTION TEST")
    print("=" * 60)

    # Load class labels
    with open(LABELS_PATH, "r", encoding="utf-8") as file:
        class_names = json.load(file)

    # Load ONNX model
    session = ort.InferenceSession(
        MODEL_PATH,
        providers=["CPUExecutionProvider"]
    )

    input_name = session.get_inputs()[0].name
    output_name = session.get_outputs()[0].name

    print("\nModel loaded successfully.")
    print("Number of classes:", len(class_names))

    # Load and preprocess image
    image = Image.open(IMAGE_PATH).convert("RGB")
    image = image.resize((224, 224), Image.Resampling.BILINEAR)

    image_array = np.asarray(image, dtype=np.float32) / 255.0
    image_array = (image_array - MEAN) / STD

    # Convert HWC to NCHW
    input_tensor = np.transpose(
        image_array, (2, 0, 1)
    )[np.newaxis, ...]

    input_tensor = input_tensor.astype(np.float32)

    # Run prediction
    logits = session.run(
        [output_name],
        {input_name: input_tensor}
    )[0][0]

    # Convert logits to probabilities
    shifted = logits - np.max(logits)
    probabilities = np.exp(shifted)
    probabilities = probabilities / np.sum(probabilities)

    # Sort top 5 predictions
    top_indices = np.argsort(probabilities)[::-1][:5]

    print("\nEXPECTED CLASS: Digital Multimeter")
    print("\nTOP 5 PREDICTIONS")
    print("-" * 60)

    for rank, index in enumerate(top_indices, start=1):
        print(
            f"{rank}. {class_names[index]} "
            f"- {probabilities[index] * 100:.2f}%"
        )

    predicted_class = class_names[int(np.argmax(probabilities))]

    print("\nFINAL RESULT")
    print("-" * 60)
    print("Predicted class:", predicted_class)
    print("Expected class: Digital Multimeter")
    print(
        "Correct prediction:",
        predicted_class == "Digital Multimeter"
    )

    print("\nTEST COMPLETED")


if __name__ == "__main__":
    main()
