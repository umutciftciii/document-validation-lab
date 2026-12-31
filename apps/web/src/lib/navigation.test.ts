import { expect, test } from "vitest";

import { safeReturnPath } from "./navigation";

const document = "/belgeler/0b9f2a3e-6c1d-4e57-9a80-3f2b7c5d1e00";

test("girişten sonra yalnızca belge sayfasına dönülür", () => {
  expect(safeReturnPath(document)).toBe(document);
  for (const value of [undefined, "//kotu.example", "https://kotu.example", "/\\kotu.example", `${document}/../..`, [document]]) {
    expect(safeReturnPath(value)).toBe("/");
  }
});
