import cytoscape from "cytoscape";
import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import { ErrorBox } from "./ErrorBox";
import { useResource } from "./useResource";
import "./Graph.css";

interface GraphProps {
  noteId?: string;
  onOpenNote: (id: string) => void;
}

const limit = 20;

const cell = 150;
const gap = 60;

function layoutComponents(graph: cytoscape.Core) {
  const components = graph
    .elements()
    .components()
    .sort((a, b) => b.nodes().length - a.nodes().length);
  const sides = components.map((c) => {
    const n = c.nodes().length;
    return n === 1 ? cell : cell * Math.max(2, Math.ceil(Math.sqrt(n) * 1.3));
  });
  const area = sides.reduce((sum, side) => sum + (side + gap) ** 2, 0);
  const rowWidth = Math.max((sides[0] ?? cell) + gap, Math.sqrt(area) * 1.4);
  let x = 0;
  let y = 0;
  let rowHeight = 0;
  components.forEach((component, i) => {
    const side = sides[i];
    if (x > 0 && x + side + gap > rowWidth) {
      x = 0;
      y += rowHeight;
      rowHeight = 0;
    }
    const n = component.nodes().length;
    const box = { x1: x, y1: y, w: side, h: side };
    if (n === 1) {
      component.nodes()[0].position({ x: x + side / 2, y: y + side / 2 });
    } else {
      component
        .layout({
          name: n <= 3 ? "circle" : "cose",
          boundingBox: box,
          padding: 30,
          animate: false,
          nodeDimensionsIncludeLabels: true,
        } as cytoscape.LayoutOptions)
        .run();
    }
    x += side + gap;
    rowHeight = Math.max(rowHeight, side + gap);
  });
  graph.fit(undefined, 50);
}

export function Graph({ noteId, onOpenNote }: GraphProps) {
  const [collectionId, setCollectionId] = useState("");
  const collections = useResource("collections", api.collections, () => false);
  const canvas = useRef<HTMLDivElement>(null);
  const openNote = useRef(onOpenNote);
  openNote.current = onOpenNote;
  const { data, loading, error, refresh } = useResource(
    JSON.stringify([noteId, collectionId]),
    (signal) => api.graph({ note_id: noteId, collection_id: collectionId, limit }, signal),
    () => false,
  );
  const graphData = error ? undefined : data;

  useEffect(() => {
    if (!canvas.current || !graphData?.nodes.length) return;
    const graph = cytoscape({
      container: canvas.current,
      elements: [
        ...graphData.nodes.map(({ id, title }) => ({
          data: { id, title },
          classes: id === noteId ? "anchor" : "",
        })),
        ...graphData.edges.map((edge) => ({ data: edge })),
      ],
      maxZoom: 2,
      minZoom: 0.2,
      style: [
        {
          selector: "node",
          style: {
            label: "data(title)",
            "background-color": "#23606b",
            color: "#172b34",
            "font-size": 12,
            "text-wrap": "ellipsis",
            "text-max-width": "108px",
            "text-valign": "bottom",
            "text-margin-y": 5,
            "text-background-color": "#fff",
            "text-background-opacity": 0.9,
            "text-background-padding": "2px",
          },
        },
        {
          selector: "node.anchor",
          style: {
            "background-color": "#253c78",
            "border-color": "#a6bae8",
            "border-width": 4,
          },
        },
        {
          selector: "edge",
          style: { width: 2, "line-color": "#9db9bf", "curve-style": "straight" },
        },
      ],
    });
    layoutComponents(graph);
    graph.on("tap", "node", (event) => openNote.current(event.target.id()));
    return () => graph.destroy();
  }, [graphData, noteId]);

  return (
    <section className="note-graph" aria-busy={loading}>
      <h1>{noteId ? "Окружение заметки" : "Граф заметок"}</h1>
      <label className="note-graph-filter">
        Подборка
        <select
          value={collectionId}
          onChange={(event) => setCollectionId(event.target.value)}
          disabled={!collections.data || !!collections.error}
        >
          <option value="">Все заметки</option>
          {collections.data?.map(({ id, title }) => (
            <option key={id} value={id}>{title}</option>
          ))}
        </select>
      </label>
      {collections.loading && <p role="status">Загружаем подборки…</p>}
      {collections.error && <ErrorBox error={collections.error} retry={collections.refresh} />}
      {loading && <p role="status">Загружаем граф…</p>}
      {error && (
        <div role="alert">
          <p className="error">Не удалось загрузить граф. {error.message}</p>
          <button type="button" onClick={refresh}>Повторить</button>
        </div>
      )}
      {!loading && graphData?.edges.length === 0 && (
        <p className="muted">Связей между заметками пока нет.</p>
      )}
      {graphData && graphData.nodes.length > 0 && (
        <>
          <div className="note-graph-canvas" ref={canvas} aria-hidden="true" />
          <ul className="note-graph-notes" aria-label="Заметки на графе">
            {graphData.nodes.map(({ id, title }) => (
              <li key={id}>
                <button type="button" onClick={() => onOpenNote(id)}>
                  {title}
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
