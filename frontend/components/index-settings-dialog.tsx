"use client";

import { useEffect, useRef, useState } from "react";
import type { DragEvent } from "react";

import { getIndexSettings, saveIndexSettings } from "@/lib/api";
import type { IndexCollectionConfig, IndexCollectionItem } from "@/lib/types";
import { ChevronDownIcon, CloseIcon } from "./icons";

type Props = {
  onClose: () => void;
  onSaved: (config: IndexCollectionConfig) => void;
};

export function IndexSettingsDialog({ onClose, onSaved }: Props) {
  const [items, setItems] = useState<IndexCollectionItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draggedIndex, setDraggedIndex] = useState<number | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    void getIndexSettings(controller.signal)
      .then((config) => setItems(config.items))
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setError("无法读取基金种类设置，请稍后重试。");
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    closeButtonRef.current?.focus();
    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape" && !saving) onClose();
    }
    window.addEventListener("keydown", closeOnEscape);
    return () => { window.removeEventListener("keydown", closeOnEscape); previousFocus?.focus(); };
  }, [onClose, saving]);

  function updateItem(id: string, changes: Partial<IndexCollectionItem>) {
    setItems((current) => current.map((item) => item.id === id ? { ...item, ...changes } : item));
    setError(null);
  }

  function move(from: number, to: number) {
    if (from === to || to < 0 || to >= items.length) return;
    setItems((current) => {
      const next = [...current];
      const [item] = next.splice(from, 1);
      next.splice(to, 0, item);
      return next.map((entry, order) => ({ ...entry, order }));
    });
  }

  function dropAt(event: DragEvent<HTMLElement>, index: number) {
    event.preventDefault();
    if (draggedIndex !== null) move(draggedIndex, index);
    setDraggedIndex(null);
    setDragOverIndex(null);
  }

  async function save() {
    if (items.some((item) => !item.onExchange && !item.offExchange)) {
      setError("每种基金至少选择一个采集范围。");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const config = await saveIndexSettings({ items: items.map((item, order) => ({ ...item, order })) });
      setItems(config.items);
      setEditing(false);
      onSaved(config);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "保存失败，请稍后重试。");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="comparison-overlay" role="dialog" aria-modal="true" aria-labelledby="index-settings-title">
      <div className="sync-info-sheet index-settings-sheet">
        <header className="comparison-header">
          <div>
            <span className="section-kicker">指数基金</span>
            <h2 id="index-settings-title">基金种类设置</h2>
          </div>
          <div className="index-settings-head-actions">
            {items.length > 0 && <button type="button" className="topbar-info-button" onClick={() => { if (editing) void save(); else setEditing(true); }} disabled={saving}>{editing ? "保存" : "编辑"}</button>}
            <button ref={closeButtonRef} className="icon-button" type="button" onClick={onClose} disabled={saving} aria-label="关闭基金种类设置"><CloseIcon /></button>
          </div>
        </header>
        <div className="index-settings-content">
          {loading ? <p className="index-settings-state">正在读取设置…</p> : error && items.length === 0 ? <p className="index-settings-state" role="alert">{error}</p> : (
            <div className="index-settings-list">
              {items.map((item, index) => (
                <section key={item.id} className={`index-settings-row${draggedIndex === index ? " dragging" : ""}${dragOverIndex === index ? " drag-over" : ""}${selectedId === item.id ? " expanded" : ""}`} onDragOver={(event) => { if (editing) { event.preventDefault(); event.dataTransfer.dropEffect = "move"; setDragOverIndex(index); } }} onDrop={(event) => dropAt(event, index)}>
                  <div className={`index-settings-row-head asset-option-row${editing ? " editing" : ""}`}>
                    {editing && <button type="button" className="drag-handle" draggable={!saving} disabled={saving} title="拖动调整顺序" onDragStart={(event) => { setDraggedIndex(index); event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", String(index)); }} onDragEnd={() => { setDraggedIndex(null); setDragOverIndex(null); }} aria-label={`拖动调整${item.name}顺序`}><span aria-hidden="true">⠿</span></button>}
                    <button type="button" className="index-settings-row-name" aria-expanded={selectedId === item.id} aria-controls={selectedId === item.id ? `index-settings-detail-${item.id}` : undefined} onClick={() => setSelectedId((current) => current === item.id ? null : item.id)}>{item.name}<ChevronDownIcon className="index-settings-chevron" /></button>
                  </div>
                  {selectedId === item.id && <div className="index-settings-detail" id={`index-settings-detail-${item.id}`}>
                    <div className="index-settings-field">
                      <span>采集范围</span>
                      <div className="index-settings-checks">
                        <label className={`tag-filter-checkbox${item.onExchange ? " active" : ""}${!editing || saving ? " disabled" : ""}`}><input type="checkbox" checked={item.onExchange} disabled={!editing || saving} onChange={(event) => updateItem(item.id, { onExchange: event.target.checked })} /><i aria-hidden="true">{item.onExchange ? "✓" : ""}</i><span>场内</span></label>
                        <label className={`tag-filter-checkbox${item.offExchange ? " active" : ""}${!editing || saving ? " disabled" : ""}`}><input type="checkbox" checked={item.offExchange} disabled={!editing || saving} onChange={(event) => updateItem(item.id, { offExchange: event.target.checked })} /><i aria-hidden="true">{item.offExchange ? "✓" : ""}</i><span>场外</span></label>
                      </div>
                    </div>
                    <label className="index-settings-field"><span>关键词</span><input value={item.keywords} disabled={!editing || saving} maxLength={200} onChange={(event) => updateItem(item.id, { keywords: event.target.value })} placeholder="多个关键词用逗号分隔" /></label>
                    <p className="index-settings-hint">多个关键词用逗号分隔，匹配其中任意一个。</p>
                  </div>}
                </section>
              ))}
            </div>
          )}
          {error && items.length > 0 && <p className="content-option-error" role="alert">{error}</p>}
        </div>
        {editing && <footer className="index-settings-footer"><button type="button" className="topbar-info-button" onClick={onClose} disabled={saving}>取消</button><button type="button" className="primary-button" onClick={() => void save()} disabled={saving}>{saving ? "保存中…" : "保存设置"}</button></footer>}
      </div>
    </div>
  );
}
