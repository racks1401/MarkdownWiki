(() => {
  const searchInput = document.getElementById("global-search-input");
  const editorInput = document.getElementById("markdown-input");
  const previewContainer = document.getElementById("markdown-preview");
  const previewStatus = document.getElementById("preview-status");
  const previewMeta = document.getElementById("preview-meta");
  const relPathInput = document.getElementById("rel_path");
  const editorForm = document.getElementById("note-editor-form");

  // Global "/" shortcut focuses search when not inside an input/textarea
  document.addEventListener("keydown", (event) => {
    const tag = (event.target && event.target.tagName) || "";
    const inEditable = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";

    if (event.key === "/" && !inEditable && searchInput) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    }

    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s" && editorForm) {
      event.preventDefault();
      editorForm.requestSubmit();
    }
  });

  if (!editorInput || !previewContainer) {
    return;
  }

  // Insert two spaces on Tab inside the Markdown editor
  editorInput.addEventListener("keydown", (event) => {
    if (event.key === "Tab") {
      event.preventDefault();
      const start = editorInput.selectionStart;
      const end = editorInput.selectionEnd;
      editorInput.value =
        editorInput.value.substring(0, start) +
        "  " +
        editorInput.value.substring(end);
      editorInput.selectionStart = editorInput.selectionEnd = start + 2;
      schedulePreview();
    }
  });

  let debounceTimer = null;
  let activeController = null;

  async function refreshPreview() {
    if (activeController) {
      activeController.abort();
    }
    activeController = new AbortController();

    if (previewStatus) {
      previewStatus.textContent = "Rendering...";
    }

    try {
      const response = await fetch("/api/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          content: editorInput.value,
          rel_path: relPathInput ? relPathInput.value : null,
        }),
        signal: activeController.signal,
      });

      if (!response.ok) {
        throw new Error(`Preview failed with ${response.status}`);
      }

      const data = await response.json();
      previewContainer.innerHTML = data.html;
      if (previewMeta) {
        previewMeta.textContent = `${data.word_count} words`;
      }
      if (previewStatus) {
        previewStatus.textContent = data.frontmatter_valid
          ? "Synced"
          : "Frontmatter warning";
      }
    } catch (err) {
      if (err.name !== "AbortError" && previewStatus) {
        previewStatus.textContent = "Preview error";
      }
    }
  }

  function schedulePreview() {
    if (previewStatus) {
      previewStatus.textContent = "Typing...";
    }
    clearTimeout(debounceTimer);
    debounceTimer = setTimeout(refreshPreview, 250);
  }

  editorInput.addEventListener("input", schedulePreview);
})();
