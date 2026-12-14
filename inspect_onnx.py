import onnxruntime as ort

model_path = r"C:\Users\marsi\Downloads\component_classifier.onnx"

print("=" * 60)
print("LABINVENTORY AI MODEL INSPECTION")
print("=" * 60)

session = ort.InferenceSession(
    model_path,
    providers=["CPUExecutionProvider"]
)

print("\nMODEL INPUTS:")
for item in session.get_inputs():
    print("Name:", item.name)
    print("Shape:", item.shape)
    print("Type:", item.type)

print("\nMODEL OUTPUTS:")
for item in session.get_outputs():
    print("Name:", item.name)
    print("Shape:", item.shape)
    print("Type:", item.type)

print("\nMODEL METADATA:")
print(session.get_modelmeta().custom_metadata_map)

print("\nINSPECTION COMPLETED")
