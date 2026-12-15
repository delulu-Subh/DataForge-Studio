(() => {
  document.querySelectorAll('.delete-run').forEach(button => {
    button.addEventListener('click', async () => {
      const runId = button.dataset.runId;
      if (!window.confirm('Delete this analysis run and its generated report files? The source dataset will remain unchanged.')) return;
      button.disabled = true;
      try {
        await DataForge.request(`/api/v1/history/${runId}`, {method:'DELETE'});
        document.querySelector(`[data-run-row="${runId}"]`)?.remove();
        DataForge.toast('Analysis run and report artifacts deleted.', 'success');
      } catch (error) {
        button.disabled = false;
        DataForge.toast(error.message, 'error');
      }
    });
  });
})();
