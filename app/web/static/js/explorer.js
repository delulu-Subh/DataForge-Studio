(() => {
  const datasetId = window.DATAFORGE_DATASET_ID;
  if (!datasetId) return;

  const table = document.getElementById("data-table");
  const search = document.getElementById("table-search");
  const count = document.getElementById("table-count");
  const error = document.getElementById("explorer-error");
  const filterColumn = document.getElementById("filter-column");
  const filterOperator = document.getElementById("filter-operator");
  const filterValue = document.getElementById("filter-value");
  const filterList = document.getElementById("active-filters");
  const columnToggles = document.getElementById("column-toggles");

  let page = 0;
  const limit = 50;
  let rows = [];
  let allColumns = [];
  let visibleColumns = [];
  let filters = [];
  let sortBy = "";
  let sortDir = "asc";
  let columnOrder = [];
  let pinnedColumn = null;

  function orderedColumns() {
    return columnOrder
      .filter((column) => visibleColumns.includes(column))
      .concat(visibleColumns.filter((column) => !columnOrder.includes(column)));
  }

  function queryParams(includeColumns = true) {
    const params = new URLSearchParams({
      offset: String(page * limit),
      limit: String(limit),
      q: search.value.trim(),
      filters: JSON.stringify(filters),
      sort_by: sortBy,
      sort_dir: sortDir,
    });
    if (includeColumns) params.set("columns", JSON.stringify(visibleColumns));
    return params;
  }

  async function load() {
    error.textContent = "";
    try {
      const result = await DataForge.request(
        `/api/v1/datasets/${datasetId}/records?${queryParams().toString()}`,
      );
      allColumns = result.all_columns || allColumns;
      rows = result.rows;
      const first = result.total_rows ? Math.min(page * limit + 1, result.total_rows) : 0;
      const last = Math.min((page + 1) * limit, result.total_rows);
      count.textContent = `Showing ${first}–${last} of ${result.total_rows.toLocaleString()} matching rows`;
      render();
    } catch (requestError) {
      error.textContent = requestError.message;
    }
  }

  function sortColumn(column) {
    if (sortBy === column) {
      sortDir = sortDir === "asc" ? "desc" : "asc";
    } else {
      sortBy = column;
      sortDir = "asc";
    }
    page = 0;
    load();
  }

  function reorderColumn(column, offset) {
    const nextOrder = columnOrder.length ? [...columnOrder] : [...allColumns];
    const currentIndex = nextOrder.indexOf(column);
    const nextIndex = currentIndex + offset;
    if (currentIndex < 0 || nextIndex < 0 || nextIndex >= nextOrder.length) return;
    nextOrder.splice(currentIndex, 1);
    nextOrder.splice(nextIndex, 0, column);
    columnOrder = nextOrder;
    render();
    renderColumnControls();
    const matchingControl = [...columnToggles.querySelectorAll("button[data-column-order]")].find(
      (button) => button.dataset.column === column && Number(button.dataset.direction) === offset,
    );
    matchingControl?.focus();
  }

  function render() {
    const thead = table.querySelector("thead");
    const tbody = table.querySelector("tbody");
    thead.replaceChildren();
    tbody.replaceChildren();

    const ordered = orderedColumns();
    const headerRow = document.createElement("tr");
    ordered.forEach((column) => {
      const header = document.createElement("th");
      const direction = sortBy === column ? sortDir : "none";
      header.textContent = column + (direction === "asc" ? " ↑" : direction === "desc" ? " ↓" : "");
      header.tabIndex = 0;
      header.setAttribute("aria-label", `Sort by ${column}. Current order: ${direction}.`);
      header.setAttribute("aria-sort", direction === "none" ? "none" : direction);
      header.addEventListener("click", () => sortColumn(column));
      header.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          sortColumn(column);
        }
      });

      // Drag-and-drop remains available, with equivalent keyboard-accessible
      // Move up / Move down controls in the column manager below.
      header.draggable = true;
      header.addEventListener("dragstart", (event) => {
        event.dataTransfer.setData("text/plain", column);
      });
      header.addEventListener("dragover", (event) => event.preventDefault());
      header.addEventListener("drop", (event) => {
        event.preventDefault();
        const from = event.dataTransfer.getData("text/plain");
        const nextOrder = columnOrder.length ? [...columnOrder] : [...allColumns];
        const fromIndex = nextOrder.indexOf(from);
        const toIndex = nextOrder.indexOf(column);
        if (fromIndex < 0 || toIndex < 0) return;
        nextOrder.splice(fromIndex, 1);
        nextOrder.splice(toIndex, 0, from);
        columnOrder = nextOrder;
        render();
        renderColumnControls();
      });
      if (pinnedColumn === column) header.classList.add("pinned-col");
      headerRow.appendChild(header);
    });
    thead.appendChild(headerRow);

    rows.forEach((row) => {
      const tr = document.createElement("tr");
      ordered.forEach((column) => {
        const td = document.createElement("td");
        td.textContent = row[column] === null ? "—" : String(row[column]);
        if (pinnedColumn === column) td.classList.add("pinned-col");
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });

    if (!rows.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = Math.max(1, ordered.length);
      td.textContent = "No matching records.";
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
  }

  function renderColumnControls() {
    columnToggles.replaceChildren();
    const currentOrder = columnOrder.length ? columnOrder : allColumns;
    currentOrder.forEach((column, index) => {
      const item = document.createElement("div");
      item.className = "column-toggle";

      const check = document.createElement("input");
      check.type = "checkbox";
      check.id = `column-toggle-${index}`;
      check.checked = visibleColumns.includes(column);
      check.addEventListener("change", () => {
        visibleColumns = check.checked
          ? [...visibleColumns, column]
          : visibleColumns.filter((candidate) => candidate !== column);
        if (!visibleColumns.length) {
          check.checked = true;
          visibleColumns = [column];
        }
        page = 0;
        load();
      });

      const label = document.createElement("label");
      label.htmlFor = check.id;
      label.textContent = column;

      const pin = document.createElement("button");
      pin.type = "button";
      pin.className = "text-button";
      pin.textContent = pinnedColumn === column ? "Unpin" : "Pin";
      pin.setAttribute(
        "aria-label",
        pinnedColumn === column ? `Unpin ${column} column` : `Pin ${column} column`,
      );
      pin.addEventListener("click", () => {
        pinnedColumn = pinnedColumn === column ? null : column;
        render();
        renderColumnControls();
      });

      const moveUp = document.createElement("button");
      moveUp.type = "button";
      moveUp.className = "text-button column-order-button";
      moveUp.textContent = "Up";
      moveUp.setAttribute("aria-label", `Move ${column} column earlier`);
      moveUp.dataset.columnOrder = "true";
      moveUp.dataset.column = column;
      moveUp.dataset.direction = "-1";
      moveUp.disabled = index === 0;
      moveUp.addEventListener("click", () => reorderColumn(column, -1));

      const moveDown = document.createElement("button");
      moveDown.type = "button";
      moveDown.className = "text-button column-order-button";
      moveDown.textContent = "Down";
      moveDown.setAttribute("aria-label", `Move ${column} column later`);
      moveDown.dataset.columnOrder = "true";
      moveDown.dataset.column = column;
      moveDown.dataset.direction = "1";
      moveDown.disabled = index === currentOrder.length - 1;
      moveDown.addEventListener("click", () => reorderColumn(column, 1));

      item.append(check, label, pin, moveUp, moveDown);
      columnToggles.appendChild(item);
    });
  }

  function renderFilters() {
    filterList.replaceChildren();
    filters.forEach((filter, index) => {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.append(document.createTextNode(
        `${filter.column} ${filter.operator} ${filter.value ?? ""}`,
      ));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.textContent = "×";
      remove.setAttribute(
        "aria-label",
        `Remove filter ${filter.column} ${filter.operator}`,
      );
      remove.addEventListener("click", () => {
        filters.splice(index, 1);
        page = 0;
        renderFilters();
        load();
      });
      chip.appendChild(remove);
      filterList.appendChild(chip);
    });
  }

  document.getElementById("add-filter").addEventListener("click", () => {
    const column = filterColumn.value;
    const operator = filterOperator.value;
    const value = filterValue.value;
    if (!column) {
      DataForge.toast("Choose a filter column.", "error");
      return;
    }
    if (!["is_null", "not_null"].includes(operator) && !value) {
      DataForge.toast("Enter a filter value.", "error");
      return;
    }
    const parsedValue = operator === "in" || operator === "between"
      ? value.split(",").map((part) => part.trim())
      : value;
    filters.push({ column, operator, value: parsedValue });
    filterValue.value = "";
    page = 0;
    renderFilters();
    load();
  });

  let searchTimer;
  search.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      page = 0;
      load();
    }, 300);
  });

  document.getElementById("prev-page").addEventListener("click", () => {
    if (page > 0) {
      page -= 1;
      load();
    }
  });
  document.getElementById("next-page").addEventListener("click", () => {
    page += 1;
    load();
  });
  document.getElementById("export-view").addEventListener("click", () => {
    const params = queryParams(false);
    params.delete("offset");
    params.delete("limit");
    params.set("columns", JSON.stringify(visibleColumns));
    window.location.href = `/api/v1/datasets/${datasetId}/export?${params.toString()}`;
  });

  (async () => {
    try {
      const schema = await DataForge.request(`/api/v1/datasets/${datasetId}/preview?limit=1`);
      allColumns = schema.columns;
      visibleColumns = [...allColumns];
      columnOrder = [...allColumns];
      allColumns.forEach((column) => {
        const option = document.createElement("option");
        option.value = column;
        option.textContent = column;
        filterColumn.appendChild(option);
      });
      renderColumnControls();
      await load();
    } catch (requestError) {
      error.textContent = requestError.message;
    }
  })();
})();
