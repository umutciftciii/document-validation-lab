import { renderToStaticMarkup } from "react-dom/server";
import { expect, test } from "vitest";

import HomePage from "./page";

test("ana sayfa ürünün henüz çalışmadığını söyler", () => {
  expect(renderToStaticMarkup(<HomePage />)).toContain("Belge işleme henüz çalışmıyor");
});
