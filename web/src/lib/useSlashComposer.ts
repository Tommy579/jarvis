import { useMemo, useRef, useState, type KeyboardEvent, type RefObject } from "react";
import {
  extractUserPrompts,
  mergePromptHistory,
  readPromptHistory,
  useJarvisStore,
} from "../store/useJarvisStore";
import { filterSlashCommands, type SlashCommandDef } from "./slashCommands";

interface UseSlashComposerOptions {
  value: string;
  setValue: (next: string) => void;
  inputRef: RefObject<HTMLTextAreaElement | null>;
  onSubmitText: (text: string) => void;
  onExecuteCommand: (cmd: string) => void;
}

export function useSlashComposer({
  value,
  setValue,
  inputRef,
  onSubmitText,
  onExecuteCommand,
}: UseSlashComposerOptions) {
  const [slashIndex, setSlashIndex] = useState(0);
  const [slashDismissed, setSlashDismissed] = useState(false);
  const [historyCursor, setHistoryCursor] = useState<number | null>(null);
  const savedDraftRef = useRef<string>("");
  const messages = useJarvisStore((s) => s.messages);

  const promptHistory = useMemo(
    () => mergePromptHistory(readPromptHistory(), extractUserPrompts(messages)),
    [messages]
  );

  const slashItems = slashDismissed ? [] : filterSlashCommands(value);
  const activeSlashIndex = slashItems.length > 0 ? Math.min(slashIndex, slashItems.length - 1) : 0;

  const resetSlashMenu = () => {
    setSlashIndex(0);
    setSlashDismissed(false);
    setHistoryCursor(null);
  };

  const selectSlashItem = (item: SlashCommandDef, fromTab = false) => {
    if ((fromTab && item.type !== "immediate") || item.type === "goal") {
      setValue(`${item.cmd} `);
      resetSlashMenu();
      inputRef.current?.focus();
      return;
    }
    resetSlashMenu();
    onExecuteCommand(item.cmd);
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (slashItems.length > 0) {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setSlashIndex((activeSlashIndex + 1) % slashItems.length);
        return;
      }
      if (e.key === "ArrowUp") {
        e.preventDefault();
        setSlashIndex((activeSlashIndex - 1 + slashItems.length) % slashItems.length);
        return;
      }
      if (e.key === "Tab") {
        e.preventDefault();
        selectSlashItem(slashItems[activeSlashIndex], true);
        return;
      }
      if (e.key === "Escape") {
        e.preventDefault();
        setSlashDismissed(true);
        return;
      }
      if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
        e.preventDefault();
        selectSlashItem(slashItems[activeSlashIndex], false);
        return;
      }
    }

    const noModifiers = !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey;
    if (noModifiers && e.key === "ArrowUp" && promptHistory.length > 0) {
      const caret = e.currentTarget.selectionStart ?? 0;
      const onFirstLine = !value.slice(0, caret).includes("\n");
      if (historyCursor !== null || value.trim() === "" || onFirstLine) {
        e.preventDefault();
        if (historyCursor === null) {
          savedDraftRef.current = value;
        }
        const nextIdx =
          historyCursor === null ? promptHistory.length - 1 : Math.max(0, historyCursor - 1);
        setHistoryCursor(nextIdx);
        setValue(promptHistory[nextIdx]);
        return;
      }
    }

    if (noModifiers && e.key === "ArrowDown" && historyCursor !== null) {
      const caretEnd = e.currentTarget.selectionEnd ?? value.length;
      const onLastLine = !value.slice(caretEnd).includes("\n");
      if (onLastLine) {
        e.preventDefault();
        if (historyCursor < promptHistory.length - 1) {
          const nextIdx = historyCursor + 1;
          setHistoryCursor(nextIdx);
          setValue(promptHistory[nextIdx]);
        } else {
          setHistoryCursor(null);
          setValue(savedDraftRef.current);
        }
        return;
      }
    }

    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      setHistoryCursor(null);
      onSubmitText(value);
    }
  };

  return {
    slashItems,
    activeSlashIndex,
    setSlashIndex,
    resetSlashMenu,
    selectSlashItem,
    handleKeyDown,
  };
}
