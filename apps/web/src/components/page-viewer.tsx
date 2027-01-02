"use client";

import { useEffect, useRef, useState } from "react";

import { pagePath } from "@/lib/api";
import { pathLabel } from "@/lib/path-label";
import type { Cell } from "@/lib/result";
import { tr } from "@/messages/tr";

const ZOOMS = [100, 150, 200, 300];

interface PageViewerProps {
  documentId: string;
  pageCount: number;
  /** Alanları adıyla taşıyan dosya: sayfası yoktur. */
  xml: boolean;
  page: number;
  onPage: (page: number) => void;
  cells: Cell[];
  schema: string;
  selected: string | null;
  onSelect: (path: string) => void;
}

const percent = (value: number) => `${value * 100}%`;

export function PageViewer(props: PageViewerProps) {
  const { documentId, pageCount, xml, page, onPage, cells, schema, selected, onSelect } = props;
  const [zoom, setZoom] = useState(0);
  const [failedPage, setFailedPage] = useState<number | null>(null);
  const marked = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    marked.current?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [selected, page, zoom]);

  if (pageCount === 0 && xml) {
    const excerpt = cells.find(({ path }) => path === selected)?.field.evidence?.excerpt;
    return (
      <section className="viewer" aria-label={tr.document.xml}>
        <h2>{tr.document.xml}</h2>
        <p>{tr.document.xmlHint}</p>
        <p aria-live="polite">
          {excerpt ? (
            <>
              {tr.document.xmlPlace}: <code>{excerpt}</code>
            </>
          ) : (
            tr.document.xmlSelect
          )}
        </p>
      </section>
    );
  }
  if (pageCount === 0) return <section className="viewer">{tr.document.noPages}</section>;
  const boxes = cells.flatMap(({ path, field }) => {
    const box = field.evidence?.page === page ? field.evidence.bbox : null;
    return box ? [{ path, box }] : [];
  });
  return (
    <section className="viewer" aria-label={tr.document.page(page, pageCount)}>
      <div className="tools">
        <button type="button" disabled={page <= 1} onClick={() => onPage(page - 1)}>
          {tr.document.previous}
        </button>
        <span aria-live="polite">{tr.document.page(page, pageCount)}</span>
        <button type="button" disabled={page >= pageCount} onClick={() => onPage(page + 1)}>
          {tr.document.next}
        </button>
        <span className="zoom">
          <button
            type="button"
            aria-label={tr.document.zoomOut}
            disabled={zoom === 0}
            onClick={() => setZoom(zoom - 1)}
          >
            −
          </button>
          <span>%{ZOOMS[zoom]}</span>
          <button
            type="button"
            aria-label={tr.document.zoomIn}
            disabled={zoom === ZOOMS.length - 1}
            onClick={() => setZoom(zoom + 1)}
          >
            +
          </button>
        </span>
      </div>
      {/* Kaydırılabilir bölge klavyeyle de kaydırılabilsin. */}
      <div className="scroll" tabIndex={0} role="region" aria-label={tr.document.pageAlt(page)}>
        {failedPage === page ? (
          <p role="alert">{tr.document.pageFailed}</p>
        ) : (
          <div className="page" style={{ width: `${ZOOMS[zoom]}%` }}>
            {/* Görüntü oturum ister ve önbelleğe alınmaz; next/image bu yüzden kullanılmaz. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              key={page}
              src={pagePath(documentId, page)}
              alt={tr.document.pageAlt(page)}
              onError={() => setFailedPage(page)}
            />
            {boxes.map(({ path, box: [x0, y0, x1, y1] }) => (
              // Fareyle kısayol: aynı seçim klavyeyle alan panelinden yapılır.
              <button
                key={path}
                ref={path === selected ? marked : undefined}
                type="button"
                tabIndex={-1}
                className={path === selected ? "source selected" : "source"}
                aria-label={`${tr.document.source}: ${pathLabel(schema, path)}`}
                aria-current={path === selected}
                title={pathLabel(schema, path)}
                style={{
                  left: percent(x0),
                  top: percent(y0),
                  width: percent(x1 - x0),
                  height: percent(y1 - y0),
                }}
                onClick={() => onSelect(path)}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
