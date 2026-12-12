import { Compartment, EditorState } from "@codemirror/state";
import { EditorView, keymap, lineNumbers } from "@codemirror/view";
import { HighlightStyle, syntaxHighlighting } from "@codemirror/language";
import { defaultKeymap, history, historyKeymap, isolateHistory } from "@codemirror/commands";
import { searchKeymap, highlightSelectionMatches } from "@codemirror/search";
import { tags } from "@lezer/highlight";
import { createEffect, onCleanup, onMount } from "solid-js";

const languages = {
  php: () => import("@codemirror/lang-php").then(({ php }) => php()),
  html: () => import("@codemirror/lang-html").then(({ html }) => html()),
  css: () => import("@codemirror/lang-css").then(({ css }) => css()),
  js: () => import("@codemirror/lang-javascript").then(({ javascript }) => javascript()),
  md: () => import("@codemirror/lang-markdown").then(({ markdown }) => markdown()),
};

const theme = EditorView.theme({
  "&": { height: "100%", color: "var(--text)", backgroundColor: "var(--bg)" },
  ".cm-scroller": { overflow: "auto", fontFamily: "var(--mono)", fontSize: ".875rem" },
  ".cm-content": { lineHeight: "1.55", paddingBlock: ".65rem", caretColor: "var(--accent)" },
  ".cm-gutters": { backgroundColor: "var(--panel)", color: "var(--muted)", borderColor: "var(--border)" },
  ".cm-cursor": { borderLeftColor: "var(--accent)" },
  "&.cm-focused": { outline: "none" },
}, { dark: true });

const highlights = HighlightStyle.define([
  { tag: [tags.keyword, tags.operatorKeyword, tags.bool, tags.null], color: "#d6a9fa" },
  { tag: [tags.string, tags.regexp, tags.attributeValue], color: "#a9d39f" },
  { tag: [tags.number, tags.atom], color: "#efba91" },
  { tag: [tags.comment, tags.meta], color: "var(--muted)", fontStyle: "italic" },
  { tag: [tags.function(tags.variableName), tags.tagName, tags.heading], color: "#91d8ee" },
  { tag: [tags.propertyName, tags.attributeName, tags.typeName], color: "#edcd8f" },
  { tag: tags.invalid, color: "var(--danger)" },
]);

export default function CodeEditor(props: {
  path: string; text: string; readOnly?: boolean; onChange?: (text: string) => void; onSave?: () => void;
  replacement?: { id: number; text: string }; acceptReplacement?: (id: number) => boolean;
}) {
  let host!: HTMLDivElement;
  const access = new Compartment();
  onMount(() => {
    const language = new Compartment();
    const editor = new EditorView({ parent: host, state: EditorState.create({
      doc: props.text,
      extensions: [
        theme, EditorView.lineWrapping, lineNumbers(), history(), keymap.of([{ key: "Mod-s", run: () => { props.onSave?.(); return true; } }, ...searchKeymap, ...defaultKeymap, ...historyKeymap]),
        highlightSelectionMatches(),
        syntaxHighlighting(highlights), language.of([]), access.of([]),
        EditorView.contentAttributes.of({ "aria-label": "File contents", spellcheck: "false" }),
        EditorView.updateListener.of((update) => {
          if (update.docChanged) props.onChange?.(update.state.doc.toString());
        }),
      ],
    }) });
    let disposed = false;
    const extension = props.path.split(".").at(-1)?.toLowerCase() ?? "";
    if (Object.hasOwn(languages, extension)) {
      void languages[extension as keyof typeof languages]().then((support) => {
        if (!disposed) editor.dispatch({ effects: language.reconfigure(support) });
      }).catch(() => { /* Keep the editor usable if a language chunk fails to load. */ });
    }
    createEffect(() => {
      const readOnly = props.readOnly ?? false;
      editor.dispatch({ effects: access.reconfigure([EditorState.readOnly.of(readOnly), EditorView.editable.of(!readOnly), EditorView.contentAttributes.of(readOnly ? { tabindex: "0" } : {})]) });
    });
    createEffect(() => {
      const replacement = props.replacement;
      if (!replacement || props.readOnly || !props.acceptReplacement?.(replacement.id)) return;
      editor.dispatch({ changes: { from: 0, to: editor.state.doc.length, insert: replacement.text },
        annotations: isolateHistory.of("full") });
    });
    onCleanup(() => { disposed = true; editor.destroy(); });
  });
  return <div class="code-editor" ref={host} />;
}
