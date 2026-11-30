/* ──────────────────────────────────────────────────────────────────
   Annotation Wizard — Model Registry
   Central configuration for all available and upcoming AI models.
   ────────────────────────────────────────────────────────────────── */

(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.AnnotationWizardModels = factory();
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const STORAGE_KEY_SELECTED_MODEL = "aw-selected-model";

  /**
   * The central registry of computer vision models.
   * To add a new model in the future:
   * 1. Add a new model specification object below.
   * 2. Connect its inference endpoint in the backend.
   * The UI will automatically render the model card and configure the workspace.
   */
  const MODEL_REGISTRY = [
    {
      id: "road-damage-yolo",
      name: "Road Damage Detection",
      task: "Object Detection",
      architecture: "YOLOv8 ONNX",
      version: "1.0.0",
      status: "available", // "available" | "coming_soon" | "deprecated"
      statusLabel: "Active & Ready",
      headline: "Turn road images into labeled datasets.",
      description: "Automated bounding box detection and labeling for road surface distress. Detects cracks, potholes, and deterioration with high precision across standard roadways.",
      supportedFormats: ["ZIP (Batch)", "JPG", "PNG", "WebP"],
      exportFormat: "YOLO (.txt)",
      limits: {
        maxZipSize: "50 MB",
        maxImages: 100,
        maxPerImage: "5 MB",
      },
      configOptions: {
        confidence: {
          label: "Confidence Threshold",
          min: 0.05,
          max: 0.95,
          step: 0.05,
          default: 0.25,
        },
        iou: {
          label: "IoU Threshold",
          min: 0.1,
          max: 0.9,
          step: 0.05,
          default: 0.45,
        },
        imageSize: {
          label: "Input Image Size",
          options: [320, 640, 1280],
          default: 640,
        },
      },
      classes: [
        {
          id: 0,
          code: "D00",
          name: "Longitudinal Cracks",
          shortLabel: "Longitudinal",
          fullName: "D00 / Longitudinal Cracks",
          color: "#ef4444",
          description: "Cracks running parallel to the direction of travel or road construction joints.",
        },
        {
          id: 1,
          code: "D10",
          name: "Transverse Cracks",
          shortLabel: "Transverse",
          fullName: "D10 / Transverse Cracks",
          color: "#f59e0b",
          description: "Lateral cracks running perpendicular to the pavement centerline.",
        },
        {
          id: 2,
          code: "D20",
          name: "Alligator Cracks",
          shortLabel: "Alligator",
          fullName: "D20 / Alligator Cracks",
          color: "#3b82f6",
          description: "Interconnected series of fatigue cracks forming polygon or mesh patterns.",
        },
        {
          id: 3,
          code: "D40",
          name: "Potholes",
          shortLabel: "Pothole",
          fullName: "D40 / Potholes",
          color: "#14b8a6",
          description: "Bowl-shaped depressions or holes formed by pavement structural failure.",
        },
      ],
      sampleDataset: {
        title: "Sample Road Dataset",
        filename: "sample-road-dataset.zip",
        url: "/sample-dataset",
        description: "Curated roadway photos containing distress instances to test auto-labeling immediately.",
      },
      sampleImage: {
        title: "Road Damage Demo Image",
        url: "/reference-image",
        filename: "reference-image.png",
      },
      endpoints: {
        predictSingle: "/predict",
        uploadRegister: "/images",
        labelBatch: "/datasets/label",
        jobs: "/datasets/jobs",
        exportJob: "/datasets/jobs/{job_id}/export",
      },
    },
  ];

  function getAllModels() {
    return MODEL_REGISTRY.slice();
  }

  function getAvailableModels() {
    return MODEL_REGISTRY.filter((m) => m.status === "available");
  }

  function getModelById(id) {
    if (!id) return MODEL_REGISTRY[0];
    return MODEL_REGISTRY.find((m) => m.id === id) || MODEL_REGISTRY[0];
  }

  function getActiveModel() {
    try {
      const savedId = localStorage.getItem(STORAGE_KEY_SELECTED_MODEL);
      if (savedId) {
        const found = MODEL_REGISTRY.find((m) => m.id === savedId && m.status === "available");
        if (found) return found;
      }
    } catch (e) {
      // LocalStorage access might fail in private windows
    }
    return MODEL_REGISTRY[0];
  }

  function setActiveModel(id) {
    const model = getModelById(id);
    try {
      localStorage.setItem(STORAGE_KEY_SELECTED_MODEL, model.id);
    } catch (e) {
      // ignore
    }
    window.dispatchEvent(
      new CustomEvent("annotationWizard:modelChanged", {
        detail: { model },
      })
    );
    return model;
  }

  function getClassColor(model, classNameOrId) {
    if (!model || !model.classes) return "#4a998b";
    const found = model.classes.find(
      (c) =>
        c.code === classNameOrId ||
        c.name === classNameOrId ||
        c.id === classNameOrId ||
        c.shortLabel === classNameOrId
    );
    return found ? found.color : "#4a998b";
  }

  return {
    registry: MODEL_REGISTRY,
    getAllModels,
    getAvailableModels,
    getModelById,
    getActiveModel,
    setActiveModel,
    getClassColor,
  };
});

