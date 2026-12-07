const localDeliveryState = { settings: null, entries: [], editingId: null };

async function localDeliveryRequest(path, options = {}) {
    const response = await fetch(`${apiBase}/api/local-delivery${path}`, {
        ...options,
        headers: {
            Authorization: `Bearer ${authToken}`,
            'Content-Type': 'application/json',
            ...options.headers
        }
    });
    const data = await response.json();
    if (!response.ok) {
        const message = typeof data.detail === 'string' ? data.detail : '请求失败，请检查输入';
        throw new Error(message);
    }
    return data;
}

function renderLocalDeliverySettings() {
    const settings = localDeliveryState.settings;
    document.getElementById('localDeliveryEndpoint').value = `${apiBase}${settings.endpoint_path}`;
    document.getElementById('localDeliveryKey').value = settings.api_key;
}

async function loadLocalDeliveryPage() {
    const error = document.getElementById('localDeliveryError');
    error.classList.add('d-none');
    try {
        // 仅进入本页面或修改配置时读取，不增加全局轮询。
        const [settings, data] = await Promise.all([
            localDeliveryRequest('/settings'),
            localDeliveryRequest('/entries')
        ]);
        localDeliveryState.settings = settings;
        localDeliveryState.entries = data.entries;
        renderLocalDeliverySettings();
        renderLocalDeliveryEntries();
    } catch (failure) {
        error.textContent = failure.message;
        error.classList.remove('d-none');
    }
}

function renderLocalDeliveryEntries() {
    const rows = document.getElementById('localDeliveryRows');
    const states = {
        active: ['生效中', 'bg-success'],
        scheduled: ['待生效', 'bg-primary'],
        expired: ['已过期', 'bg-secondary'],
        disabled: ['已停用', 'bg-secondary']
    };
    rows.innerHTML = localDeliveryState.entries.length
        ? localDeliveryState.entries.map(entry => {
            const [state, color] = states[entry.state];
            const displayTime = value => value ? value.slice(0, 19).replace('T', ' ') : '不限';
            const content = entry.content.length > 80 ? `${entry.content.slice(0, 80)}…` : entry.content;
            return `<tr>
                <td><div class="fw-semibold">${escapeHtml(entry.sku)}</div>
                    <div class="small text-muted text-break mt-1">${escapeHtml(content)}</div></td>
                <td class="small text-nowrap">${escapeHtml(displayTime(entry.valid_from))}<br>
                    <span class="text-muted">至</span> ${escapeHtml(displayTime(entry.valid_until))}</td>
                <td><span class="badge ${color}">${state}</span></td>
                <td><div class="d-flex flex-wrap gap-2">
                    <button class="btn btn-sm btn-outline-primary" type="button" onclick="editLocalDeliveryEntry(${entry.id})">编辑</button>
                    <button class="btn btn-sm btn-outline-secondary" type="button" onclick="showLocalDeliveryConfig(${entry.id})">接入 / 预览</button>
                    <button class="btn btn-sm btn-outline-danger" type="button" onclick="deleteLocalDeliveryEntry(${entry.id})">删除</button>
                </div></td>
            </tr>`;
        }).join('')
        : '<tr><td colspan="4" class="text-muted py-4 text-center">添加 SKU 和返回内容后即可调用接口。</td></tr>';
}

function resetLocalDeliveryForm() {
    localDeliveryState.editingId = null;
    document.getElementById('localDeliveryForm').reset();
    document.getElementById('localDeliveryFormTitle').textContent = '添加数据';
    document.getElementById('localDeliverySave').textContent = '保存数据';
}

function editLocalDeliveryEntry(id) {
    const entry = localDeliveryState.entries.find(row => row.id === id);
    if (!entry) return;
    localDeliveryState.editingId = id;
    document.getElementById('localDeliverySku').value = entry.sku;
    document.getElementById('localDeliveryContent').value = entry.content;
    document.getElementById('localDeliveryFrom').value = entry.valid_from?.slice(0, 19) || '';
    document.getElementById('localDeliveryUntil').value = entry.valid_until?.slice(0, 19) || '';
    document.getElementById('localDeliveryEnabled').checked = entry.enabled;
    document.getElementById('localDeliveryFormTitle').textContent = '编辑数据';
    document.getElementById('localDeliverySave').textContent = '保存修改';
    document.getElementById('localDeliverySku').focus();
}

async function saveLocalDeliveryEntry(event) {
    event.preventDefault();
    const button = document.getElementById('localDeliverySave');
    const id = localDeliveryState.editingId;
    button.disabled = true;
    try {
        await localDeliveryRequest(id === null ? '/entries' : `/entries/${id}`, {
            method: id === null ? 'POST' : 'PUT',
            body: JSON.stringify({
                sku: document.getElementById('localDeliverySku').value.trim(),
                content: document.getElementById('localDeliveryContent').value,
                valid_from: document.getElementById('localDeliveryFrom').value || null,
                valid_until: document.getElementById('localDeliveryUntil').value || null,
                enabled: document.getElementById('localDeliveryEnabled').checked
            })
        });
        resetLocalDeliveryForm();
        await loadLocalDeliveryPage();
        showToast('发货数据已保存，接口立即生效', 'success');
    } catch (failure) {
        showToast(failure.message, 'danger');
    } finally {
        button.disabled = false;
    }
}

async function deleteLocalDeliveryEntry(id) {
    if (!confirm('删除这条发货数据？删除后对应时段将无法获取该内容。')) return;
    try {
        await localDeliveryRequest(`/entries/${id}`, { method: 'DELETE' });
        if (localDeliveryState.editingId === id) resetLocalDeliveryForm();
        await loadLocalDeliveryPage();
        showToast('已删除', 'success');
    } catch (failure) {
        showToast(failure.message, 'danger');
    }
}

async function rotateLocalDeliveryKey() {
    if (!confirm('重置接口密钥后，已有 API 卡券的请求头也需要更新。继续重置？')) return;
    try {
        localDeliveryState.settings = await localDeliveryRequest('/settings/rotate-key', { method: 'POST' });
        renderLocalDeliverySettings();
        // 已打开的接入配置也应失效，避免继续复制旧密钥。
        bootstrap.Modal.getInstance(document.getElementById('localDeliveryConfigModal'))?.hide();
        document.getElementById('localDeliveryConfigHeaders').value = '';
        showToast('密钥已重置，请更新 API 卡券请求头', 'success');
    } catch (failure) {
        showToast(failure.message, 'danger');
    }
}

async function copyLocalDeliveryField(id) {
    const field = document.getElementById(id);
    if (!field?.value) return;
    try {
        await navigator.clipboard.writeText(field.value);
        showToast('已复制', 'success');
    } catch {
        showToast('复制失败，请手动复制字段内容', 'warning');
    }
}

function copyLocalDeliveryValue(type) {
    return copyLocalDeliveryField(type === 'key' ? 'localDeliveryKey' : 'localDeliveryEndpoint');
}

async function showLocalDeliveryConfig(id) {
    const entry = localDeliveryState.entries.find(row => row.id === id);
    if (!entry || !localDeliveryState.settings) return;
    document.getElementById('localDeliveryConfigUrl').value = document.getElementById('localDeliveryEndpoint').value;
    document.getElementById('localDeliveryConfigHeaders').value = JSON.stringify({
        'X-Delivery-Key': localDeliveryState.settings.api_key
    }, null, 2);
    document.getElementById('localDeliveryConfigParams').value = JSON.stringify({ sku: entry.sku }, null, 2);
    const preview = document.getElementById('localDeliveryPreview');
    preview.textContent = '正在读取当前有效数据…';
    bootstrap.Modal.getOrCreateInstance(document.getElementById('localDeliveryConfigModal')).show();
    try {
        const result = await localDeliveryRequest(`/preview?sku=${encodeURIComponent(entry.sku)}`);
        preview.textContent = JSON.stringify(result, null, 2);
    } catch (failure) {
        preview.textContent = failure.message;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('localDeliveryForm')?.addEventListener('submit', saveLocalDeliveryEntry);
});
