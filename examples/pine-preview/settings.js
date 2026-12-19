export function settingsFields(schema, kind, values) {
    const groups = Map.groupBy(schema, field => kind === 'props' ? 'Strategy properties' : field.group || 'Inputs');
    return Array.from(groups, ([title, fields]) => {
        const group = document.createElement('details');
        group.open = kind === 'inputs';
        const summary = document.createElement('summary');
        summary.textContent = title;
        group.append(summary);
        for (const field of fields) group.append(fieldRow(field, kind, values[field.key] ?? field.defval));
        return group;
    });
}

function fieldRow(field, kind, value) {
    const row = document.createElement('label');
    row.className = 'setting';
    const title = document.createElement('span');
    title.textContent = field.title;
    if (field.tooltip) title.title = field.tooltip;
    row.append(title);

    const control = field.options?.length ? document.createElement('select') : document.createElement('input');
    if (field.options?.length) {
        for (const option of field.options) control.add(new Option(option, option));
    } else if (field.type === 'bool') {
        control.type = 'checkbox';
        control.checked = value;
    } else if (['int', 'float', 'price'].includes(field.type)) {
        control.type = 'number';
        control.step = field.step ?? (field.type === 'int' ? 1 : 'any');
        control.required = true;
        if (field.min != null) control.min = field.min;
        if (field.max != null) control.max = field.max;
    } else if (field.type === 'color') {
        control.pattern = '#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?';
        control.required = true;
        control.placeholder = '#RRGGBBAA';
        const color = document.createElement('input');
        color.type = 'color';
        color.value = String(value).slice(0, 7);
        color.setAttribute('aria-label', field.title + ' swatch');
        color.addEventListener('input', () => {
            control.value = color.value + control.value.slice(7, 9);
        });
        control.addEventListener('input', () => {
            if (control.validity.valid) color.value = control.value.slice(0, 7);
        });
        const controls = document.createElement('span');
        controls.className = 'color-controls';
        controls.append(control, color);
        row.append(controls);
    } else if (field.type === 'session') {
        control.required = true;
        control.pattern = '(24x7|[0-9]{4}-[0-9]{4}(,[0-9]{4}-[0-9]{4})*(:[1-7]+)?)';
    } else if (field.type === 'timeframe') {
        control.placeholder = 'Auto';
    }

    Object.assign(control.dataset, { kind, key: field.key, defaultValue: JSON.stringify(field.defval ?? '') });
    control.value = value ?? '';
    if (field.type !== 'color') row.append(control);
    return row;
}
