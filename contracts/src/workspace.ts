export const routes = {
  overview: "/t4panel",
  files: "/t4panel/filemanager",
  database: "/t4panel/database",
} as const;

export type WorkspaceView = keyof typeof routes;
