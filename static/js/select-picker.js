/* Shared select presentation; native controls remain the form/value source. */
(() => {
    const states = new WeakMap();
    const selectedDescriptor = Object.getOwnPropertyDescriptor(HTMLOptionElement.prototype, 'selected');
    const trackedOptions = new WeakSet();
    let active = null;
    let sequence = 0;

    function enhance(select) {
        if (states.has(select)) return states.get(select);
        const inline = select.multiple || select.size > 1;
        const account = select.id === 'accountSelect';
        const id = `selectPicker${++sequence}`;
        const wrapper = document.createElement('div');
        wrapper.className = 'select-picker';
        if (select.classList.contains('form-select-sm')) wrapper.classList.add('select-picker-sm');
        for (const cls of select.classList) {
            if (/^(w-|m[setbxy]?-|flex-)/.test(cls)) wrapper.classList.add(cls);
        }
        const label = (account ? '选择账号' : select.getAttribute('aria-label')) || select.labels[0]?.textContent.trim()
            || select.parentElement.querySelector('.form-label')?.textContent.trim() || '选择选项';
        const trigger = document.createElement('button');
        trigger.type = 'button';
        trigger.id = `${id}Trigger`;
        trigger.className = 'account-picker-trigger select-picker-trigger';
        trigger.setAttribute('role', 'combobox');
        trigger.setAttribute('aria-label', label);
        trigger.setAttribute('aria-haspopup', 'listbox');
        trigger.setAttribute('aria-expanded', 'false');
        trigger.setAttribute('aria-controls', `${id}List`);
        trigger.innerHTML = `${account ? '<i class="bi bi-person" aria-hidden="true"></i>' : ''}<span class="account-picker-label"></span><span class="account-picker-status"></span><i class="bi bi-chevron-down account-picker-chevron" aria-hidden="true"></i>`;
        const list = document.createElement('div');
        list.id = `${id}List`;
        list.className = 'account-picker-list select-picker-list';
        list.setAttribute('role', 'listbox');
        list.setAttribute('aria-label', label);
        list.hidden = !inline;
        if (inline) {
            wrapper.classList.add('select-picker-inline');
            list.setAttribute('aria-multiselectable', String(select.multiple));
            list.tabIndex = 0;
        }
        const error = document.createElement('div');
        error.className = 'select-picker-error';
        error.setAttribute('role', 'alert');
        error.id = `${id}Error`;
        error.hidden = true;
        select.before(wrapper);
        wrapper.append(select);
        if (!inline) wrapper.append(trigger);
        wrapper.append(list, error);
        select.classList.add('select-picker-native');
        select.tabIndex = -1;
        select.setAttribute('aria-hidden', 'true');
        const state = { select, wrapper, trigger, list, error, inline, account, id, items: [], focused: -1 };
        states.set(select, state);

        function syncSelection() {
            const selected = Array.from(select.selectedOptions);
            const first = selected[0];
            trigger.querySelector('.account-picker-label').textContent =
                first?.dataset.label || first?.textContent || select.getAttribute('placeholder') || '请选择';
            trigger.querySelector('.account-picker-status').textContent = first?.dataset.status || '';
            trigger.classList.toggle('has-value', Boolean(select.value));
            state.items.forEach(({ option, row }) => {
                row.setAttribute('aria-selected', String(option.selected));
            });
            if (select.validity.valid) {
                error.hidden = true;
                (inline ? list : trigger).removeAttribute('aria-invalid');
                (inline ? list : trigger).removeAttribute('aria-describedby');
            }
        }
        state.syncSelection = syncSelection;

        function render() {
            if (!select.isConnected) {
                state.observer.disconnect();
                close(state);
                list.remove();
                return;
            }
            wrapper.style.width = select.style.width || '';
            wrapper.hidden = select.hidden || getComputedStyle(select).display === 'none';
            trigger.disabled = select.disabled;
            list.setAttribute('aria-disabled', String(select.disabled));
            if (inline) list.tabIndex = select.disabled ? -1 : 0;
            if (select.disabled || wrapper.hidden) close(state);
            list.replaceChildren();
            state.items = [];
            function heading(text) {
                const row = document.createElement('div');
                row.className = 'account-picker-group';
                row.setAttribute('role', 'presentation');
                row.textContent = text;
                list.append(row);
            }
            Array.from(select.children).forEach(child => {
                if (child.tagName === 'OPTGROUP') {
                    heading(child.label);
                    Array.from(child.children).forEach(option => addOption(option, child.disabled));
                } else if (child.tagName === 'OPTION') {
                    addOption(child, false);
                }
            });
            function addOption(option, groupDisabled) {
                if (!trackedOptions.has(option)) {
                    // Existing code also changes option.selected directly for multi-selects.
                    Object.defineProperty(option, 'selected', {
                        configurable: true,
                        get() { return selectedDescriptor.get.call(this); },
                        set(value) {
                            selectedDescriptor.set.call(this, value);
                            syncSelection();
                        }
                    });
                    trackedOptions.add(option);
                }
                if (option.hidden) return;
                if (account && option.disabled && /^---/.test(option.textContent)) {
                    heading(option.textContent.replace(/^-+\s*|\s*-+$/g, ''));
                    return;
                }
                const row = document.createElement('div');
                row.id = `${id}Option${state.items.length}`;
                row.className = 'account-picker-option';
                row.setAttribute('role', 'option');
                const disabled = option.disabled || groupDisabled;
                row.setAttribute('aria-disabled', String(disabled));
                row.innerHTML = `${account ? '<i class="bi bi-person account-picker-avatar" aria-hidden="true"></i>' : ''}<span class="account-picker-copy"><span class="account-picker-name"></span><span class="account-picker-detail"></span></span><i class="bi bi-check2 account-picker-check" aria-hidden="true"></i>`;
                row.querySelector('.account-picker-name').textContent = option.dataset.label || option.textContent;
                row.querySelector('.account-picker-detail').textContent = option.dataset.status || '';
                state.items.push({ option, row, disabled });
                list.append(row);
            }
            syncSelection();
            state.focused = -1;
            (inline ? list : trigger).removeAttribute('aria-activedescendant');
            if (active === state) {
                position(state);
                focusSelected();
            }
        }
        state.render = render;

        function setFocused(index) {
            state.focused = index;
            state.items.forEach(({ row }, i) => row.classList.toggle('is-focused', i === index));
            const row = state.items[index]?.row;
            const control = inline ? list : trigger;
            if (!row) {
                control.removeAttribute('aria-activedescendant');
                return;
            }
            control.setAttribute('aria-activedescendant', row.id);
            const top = row.offsetTop;
            if (top < list.scrollTop) list.scrollTop = top;
            if (top + row.offsetHeight > list.scrollTop + list.clientHeight) {
                list.scrollTop = top + row.offsetHeight - list.clientHeight;
            }
        }
        function focusSelected() {
            let index = state.items.findIndex(item => item.option.selected && !item.disabled);
            if (index < 0) index = state.items.findIndex(item => !item.disabled);
            setFocused(index);
        }
        function open() {
            if (select.disabled) return;
            if (active) close(active);
            render();
            if (inline) return;
            active = state;
            (select.closest('.modal') || document.body).append(list);
            list.hidden = false;
            trigger.setAttribute('aria-expanded', 'true');
            list.scrollTop = 0;
            position(state);
            focusSelected();
        }
        function choose(index) {
            const item = state.items[index];
            if (!item || item.disabled || select.disabled) return;
            if (select.multiple) {
                item.option.selected = !item.option.selected;
            } else {
                select.selectedIndex = item.option.index;
            }
            syncSelection();
            if (!inline) {
                close(state);
                trigger.focus({ preventScroll: true });
            }
            select.dispatchEvent(new Event('input', { bubbles: true }));
            select.dispatchEvent(new Event('change', { bubbles: true }));
        }
        trigger.addEventListener('click', () => active === state ? close(state) : open());
        const control = inline ? list : trigger;
        control.addEventListener('keydown', event => {
            if (select.disabled) return;
            if (event.key === 'Tab' || event.key === 'Escape') {
                close(state);
                if (event.key === 'Escape') event.preventDefault();
                return;
            }
            const keys = ['ArrowDown', 'ArrowUp', 'Home', 'End', 'Enter', ' '];
            if (!keys.includes(event.key)) return;
            if (!inline && active !== state) {
                if (['Enter', ' '].includes(event.key)) return;
                event.preventDefault();
                open();
                return;
            }
            event.preventDefault();
            if (['Enter', ' '].includes(event.key)) {
                choose(state.focused);
                return;
            }
            const available = state.items.map((item, index) => item.disabled ? -1 : index).filter(index => index >= 0);
            if (!available.length) return;
            const current = available.indexOf(state.focused);
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? available.length - 1
                : (current + (event.key === 'ArrowUp' ? -1 : 1) + available.length) % available.length;
            setFocused(available[next]);
        });
        list.addEventListener('mousedown', event => {
            if (inline) list.focus({ preventScroll: true });
            event.preventDefault();
        });
        list.addEventListener('click', event => {
            const row = event.target.closest('.account-picker-option');
            if (row) choose(state.items.findIndex(item => item.row === row));
        });
        list.addEventListener('pointermove', event => {
            const row = event.target.closest('.account-picker-option');
            const index = state.items.findIndex(item => item.row === row && !item.disabled);
            if (index >= 0) setFocused(index);
        });
        if (inline) list.addEventListener('focus', focusSelected);
        select.addEventListener('focus', () => control.focus({ preventScroll: true }));
        select.addEventListener('change', syncSelection);
        select.addEventListener('invalid', event => {
            event.preventDefault();
            error.textContent = select.validationMessage;
            error.hidden = false;
            control.setAttribute('aria-invalid', 'true');
            control.setAttribute('aria-describedby', error.id);
            if (wrapper.getClientRects().length) control.focus({ preventScroll: true });
        });
        select.form?.addEventListener('reset', () => queueMicrotask(() => {
            close(state);
            error.hidden = true;
            control.removeAttribute('aria-invalid');
            control.removeAttribute('aria-describedby');
            syncSelection();
        }));
        for (const name of ['value', 'selectedIndex']) {
            const descriptor = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, name);
            Object.defineProperty(select, name, {
                configurable: true,
                get() { return descriptor.get.call(this); },
                set(value) {
                    descriptor.set.call(this, value);
                    syncSelection();
                }
            });
        }
        state.observer = new MutationObserver(render);
        state.observer.observe(select, { childList: true, subtree: true, characterData: true, attributes: true });
        render();
        return state;
    }

    function close(state) {
        if (state.inline) return;
        state.list.hidden = true;
        state.trigger.setAttribute('aria-expanded', 'false');
        state.trigger.removeAttribute('aria-activedescendant');
        state.wrapper.append(state.list);
        if (active === state) active = null;
    }

    function position(state) {
        const rect = state.trigger.getBoundingClientRect();
        if (rect.bottom < 0 || rect.top > innerHeight) {
            close(state);
            return;
        }
        const width = Math.min(Math.max(rect.width, 180), innerWidth - 24);
        const left = Math.max(12, Math.min(rect.left, innerWidth - width - 12));
        const below = innerHeight - rect.bottom - 18;
        const above = rect.top - 18;
        const upwards = below < 150 && above > below;
        const height = Math.min(280, Math.max(60, upwards ? above : below));
        Object.assign(state.list.style, {
            width: `${width}px`, left: `${left}px`, maxHeight: `${height}px`,
            top: upwards ? 'auto' : `${rect.bottom + 7}px`,
            bottom: upwards ? `${innerHeight - rect.top + 7}px` : 'auto'
        });
    }

    function scan(node) {
        if (!(node instanceof Element)) return;
        if (node.matches('select')) enhance(node);
        node.querySelectorAll('select').forEach(enhance);
    }
    function init() {
        scan(document.body);
        new MutationObserver(records => {
            records.forEach(record => {
                record.addedNodes.forEach(scan);
                record.removedNodes.forEach(node => {
                    if (!(node instanceof Element)) return;
                    const selects = node.matches('select') ? [node] : Array.from(node.querySelectorAll('select'));
                    selects.forEach(select => {
                        if (select.isConnected) return;
                        const state = states.get(select);
                        state?.observer.disconnect();
                        if (state) close(state);
                        states.delete(select);
                    });
                });
            });
        }).observe(document.body, { childList: true, subtree: true });
    }
    document.addEventListener('click', event => {
        if (active && !active.wrapper.contains(event.target) && !active.list.contains(event.target)) close(active);
    });
    document.addEventListener('scroll', event => {
        if (active && !active.list.contains(event.target)) position(active);
    }, true);
    window.addEventListener('resize', () => { if (active) position(active); });
    document.addEventListener('hide.bs.modal', () => { if (active) close(active); });
    document.addEventListener('focusin', event => {
        if (active && event.target !== active.trigger && !active.list.contains(event.target)) close(active);
    });
    window.syncSelectPicker = select => {
        if (select) enhance(select).render();
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();
