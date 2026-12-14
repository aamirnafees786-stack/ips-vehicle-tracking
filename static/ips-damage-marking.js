(() => {
  "use strict";

  const colors = {
    red: "#d21f3c",
    blue: "#28669b",
    green: "#1d9b63"
  };

  document.querySelectorAll("[data-damage-diagram]").forEach(svg => {
    const layer = svg.querySelector("[data-damage-layer]");
    const input = document.getElementById(svg.dataset.input);
    const colorSelect = document.getElementById(svg.dataset.colorSelect);
    const deleteButton = document.getElementById(svg.dataset.deleteButton);
    const clearButton = document.getElementById(svg.dataset.clearButton);
    const count = document.getElementById(svg.dataset.count);
    if (!layer || !input || !colorSelect) return;

    const stageSelect = document.getElementById(svg.dataset.stageSelect);
    const stageDefaultColor = () => {
      if (!stageSelect) return svg.dataset.defaultColor || "red";
      return stageSelect.value === "delivery" ? "blue" : "red";
    };
    let defaultColor = stageDefaultColor();
    let marks = [];
    let selected = -1;

    try {
      const parsed = JSON.parse(input.value || "[]");
      if (Array.isArray(parsed)) {
        marks = parsed.filter(m =>
          m && Number.isFinite(Number(m.x)) &&
          Number.isFinite(Number(m.y)) &&
          Number(m.x) >= 0 && Number(m.x) <= 600 &&
          Number(m.y) >= 0 && Number(m.y) <= 300
        ).map(m => ({
          x: Number(m.x),
          y: Number(m.y),
          color: colors[m.color] ? m.color : defaultColor
        })).slice(0, 100);
      }
    } catch (_) {
      marks = [];
    }

    colorSelect.value = defaultColor;

    if (stageSelect) {
      stageSelect.addEventListener("change", () => {
        marks = [];
        selected = -1;
        defaultColor = stageDefaultColor();
        colorSelect.value = defaultColor;
        draw();
      });
    }

    function draw() {
      layer.replaceChildren();
      marks.forEach((mark, index) => {
        const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        circle.setAttribute("cx", mark.x);
        circle.setAttribute("cy", mark.y);
        circle.setAttribute("r", index === selected ? "11" : "9");
        circle.setAttribute("fill", colors[mark.color] || colors[defaultColor]);
        circle.setAttribute("stroke", "#fff");
        circle.setAttribute("stroke-width", index === selected ? "4" : "2");
        circle.style.cursor = "pointer";
        circle.addEventListener("click", event => {
          event.stopPropagation();
          selected = index;
          colorSelect.value = marks[index].color;
          draw();
        });
        layer.appendChild(circle);
      });
      input.value = JSON.stringify(marks);
      if (count) count.textContent = marks.length + " marks" +
        (selected >= 0 ? " · Mark " + (selected + 1) + " selected" : "");
      if (deleteButton) deleteButton.disabled = selected < 0;
    }

    svg.addEventListener("click", event => {
      if (marks.length >= 100) return;
      const point = svg.createSVGPoint();
      point.x = event.clientX;
      point.y = event.clientY;
      const matrix = svg.getScreenCTM();
      if (!matrix) return;
      const position = point.matrixTransform(matrix.inverse());
      if (position.x < 0 || position.x > 600 || position.y < 0 || position.y > 300) return;

      marks.push({
        x: Math.round(position.x * 10) / 10,
        y: Math.round(position.y * 10) / 10,
        color: colorSelect.value
      });
      selected = marks.length - 1;
      draw();
    });

    colorSelect.addEventListener("change", () => {
      if (selected >= 0 && marks[selected]) {
        marks[selected].color = colorSelect.value;
        draw();
      }
    });

    if (deleteButton) deleteButton.addEventListener("click", () => {
      if (selected < 0) return;
      marks.splice(selected, 1);
      selected = -1;
      draw();
    });

    if (clearButton) clearButton.addEventListener("click", () => {
      marks = [];
      selected = -1;
      draw();
    });

    draw();
  });
})();
