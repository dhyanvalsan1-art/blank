const urlForm = document.getElementById("urlForm");
const uploadForm = document.getElementById("uploadForm");
const progressBar = document.getElementById("progressBar");
const statusText = document.getElementById("statusText");
const errorText = document.getElementById("errorText");
const downloadBtn = document.getElementById("downloadBtn");

let pollTimer = null;

function resetUi() {
  errorText.textContent = "";
  downloadBtn.classList.add("d-none");
  downloadBtn.removeAttribute("href");
  progressBar.style.width = "0%";
  progressBar.textContent = "0%";
  statusText.textContent = "Task started...";
}

function updateProgress(percent) {
  const safePercent = Math.max(0, Math.min(100, Number(percent) || 0));
  progressBar.style.width = `${safePercent}%`;
  progressBar.textContent = `${safePercent}%`;
}

function startPolling(taskId) {
  if (pollTimer) {
    clearInterval(pollTimer);
  }

  pollTimer = setInterval(async () => {
    try {
      const res = await fetch(`/api/status/${taskId}`);
      const data = await res.json();

      if (!res.ok) {
        throw new Error(data.error || "Failed to get status.");
      }

      updateProgress(data.progress);
      statusText.textContent = `${data.stage || "Processing"} (${data.status})`;

      if (data.status === "completed") {
        clearInterval(pollTimer);
        pollTimer = null;
        updateProgress(100);
        downloadBtn.href = data.download_url;
        downloadBtn.classList.remove("d-none");
        statusText.textContent = `Done. ${data.filename || "File ready"} available.`;
      } else if (data.status === "failed") {
        clearInterval(pollTimer);
        pollTimer = null;
        errorText.textContent = data.error || "Task failed.";
      }
    } catch (err) {
      clearInterval(pollTimer);
      pollTimer = null;
      errorText.textContent = err.message || "Unexpected polling error.";
    }
  }, 1200);
}

urlForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  resetUi();

  const mediaUrl = document.getElementById("mediaUrl").value.trim();
  const outputFormat = document.getElementById("outputFormat").value;

  try {
    const res = await fetch("/api/start-url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: mediaUrl, format: outputFormat }),
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Unable to start URL task.");
    }
    startPolling(data.task_id);
  } catch (err) {
    errorText.textContent = err.message || "Failed to start task.";
  }
});

uploadForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  resetUi();

  const fileInput = document.getElementById("mp4File");
  const file = fileInput.files[0];
  if (!file) {
    errorText.textContent = "Please select an MP4 file.";
    return;
  }

  const formData = new FormData();
  formData.append("file", file);

  try {
    const res = await fetch("/api/start-upload", {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) {
      throw new Error(data.error || "Unable to start upload task.");
    }
    startPolling(data.task_id);
  } catch (err) {
    errorText.textContent = err.message || "Failed to start upload task.";
  }
});
