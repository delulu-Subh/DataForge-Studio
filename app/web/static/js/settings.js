(() => {
  const button = document.getElementById("run-diagnostics");
  if (!button) return;

  const status = document.getElementById("diagnostics-status");
  const output = document.getElementById("diagnostics-output");

  button.addEventListener("click", async () => {
    button.disabled = true;
    output.hidden = false;
    output.textContent = "Checking…";
    status.textContent = "Storage diagnostics are running.";

    try {
      const result = await DataForge.request("/api/v1/system/diagnostics");
      output.textContent = JSON.stringify(result, null, 2);
      status.textContent = "Storage diagnostics completed successfully.";
    } catch (error) {
      output.textContent = error.message;
      status.textContent = `Storage diagnostics failed: ${error.message}`;
    } finally {
      button.disabled = false;
    }
  });
})();
