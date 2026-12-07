const paths = {
  terminal: "m4 6 6 6-6 6m9 0h7",
  overview: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  files: "M3 7V5a1 1 0 0 1 1-1h5l2 3h9a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z",
  database: "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0m0 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0",
  bot: "M5 8h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2zm7 0V4m-2 0h4m-6 9v2m8-2v2",
  file: "M6 3h8l4 4v14H6z M14 3v5h4M9 12h6m-6 4h6",
  table: "M3 5h18v14H3z M3 10h18m-12 0v9m6-9v9",
  chevron: "m9 6 6 6-6 6",
  refresh: "M20 7v5h-5M4 17v-5h5m-4-3a8 8 0 0 1 13-3l2 3M4 15l2 3a8 8 0 0 0 13-3",
  history: "M4 5v4h4M5 9a8 8 0 1 1-1 6m8-7v4l3 2",
  search: "M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0m-2 4 6 6",
  more: "M12 5h.01M12 12h.01M12 19h.01",
  lock: "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3m-4 5v2",
  alert: "M12 3 2 20h20z M12 9v4m0 3v.1",
} as const;

export function Icon(props: { name: keyof typeof paths }) {
  return <svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none"
    stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">
    <path d={paths[props.name]} />
  </svg>;
}
