export function downloadBlobFile(
  file: { blob: Blob; filename: string | null },
  fallbackName: string,
): void {
  const url = URL.createObjectURL(file.blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = file.filename ?? fallbackName;
  link.click();
  URL.revokeObjectURL(url);
}
