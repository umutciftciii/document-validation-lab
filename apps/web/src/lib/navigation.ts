/** Girişten sonra yalnızca uygulamanın kendi belge sayfalarına dönülür; başka adres kabul edilmez. */
export function safeReturnPath(value: string | string[] | undefined): string {
  return typeof value === "string" && /^\/belgeler\/[0-9a-f-]{36}$/.test(value) ? value : "/";
}

/** Tam sayfa geçiş: önceki kullanıcının verisi bellekte kalmaz. */
export function goToLogin(): void {
  const { pathname } = window.location;
  const target = safeReturnPath(pathname);
  window.location.assign(target === "/" ? "/giris" : `/giris?donus=${encodeURIComponent(target)}`);
}

export function goTo(path: string): void {
  window.location.assign(path);
}
