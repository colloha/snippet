const fileInput = document.querySelector("#file");
const dropzone = document.querySelector("#dropzone");
const fileLabel = document.querySelector("#file-label");
const convertButton = document.querySelector("#convert");
const status = document.querySelector("#status");
const download = document.querySelector("#download");
const cols = document.querySelector("#cols");
const fps = document.querySelector("#fps");

cols.addEventListener("input", () => {
  document.querySelector("#cols-output").value = cols.value;
});

fps.addEventListener("input", () => {
  document.querySelector("#fps-output").value = fps.value;
});

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  if (file) {
    fileLabel.textContent = file.name;
    convertButton.disabled = false;
    download.hidden = true;
  }
});

for (const eventName of ["dragenter", "dragover"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventEventDefault?.();
    event.preventDefault();
    dropzone.classList.add("dragging");
  });
}

for (const eventName of ["dragleave", "drop"]) {
  dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragging");
  });
}

dropzone.addEventListener("drop", (event) => {
  if (!event.dataTransfer.files.length) return;
  fileInput.files = event.dataTransfer.files;
  fileLabel.textContent = event.dataTransfer.files[0].name;
  convertButton.disabled = false;
  download.hidden = true;
});

async function pollJob(jobId) {
  while (true) {
    const response = await fetch(`/jobs/${jobId}`);
    if (!response.ok) throw new Error("Could not read job status");
    const job = await response.json();

    if (job.status === "done") {
      status.textContent = "Conversion complete.";
      download.href = job.download_url;
      download.hidden = false;
      convertButton.disabled = false;
      return;
    }

    if (job.status === "failed") {
      throw new Error(job.error || "Conversion failed");
    }

    status.textContent = job.status === "processing"
      ? "Rendering ASCII frames..."
      : "Waiting for the converter...";
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
}

convertButton.addEventListener("click", async () => {
  const file = fileInput.files[0];
  if (!file) return;

  convertButton.disabled = true;
  download.hidden = true;
  status.textContent = "Uploading...";

  const form = new FormData();
  form.append("file", file);

  try {
    const response = await fetch(`/jobs?cols=${cols.value}&fps=${fps.value}`, {
      method: "POST",
      body: form,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "Upload failed");
    await pollJob(result.job_id);
  } catch (error) {
    status.textContent = error.message;
    convertButton.disabled = false;
  }
});
