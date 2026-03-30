"use client";

import { useCallback, useEffect } from "react";
import { useDispatch, useSelector } from "react-redux";
import { v4 as uuidv4 } from "uuid";
import { RootState, AppDispatch } from "@/redux/store";
import { setThreadId, clearThread } from "@/redux/copilotkit/reducer";

const THREAD_STORAGE_KEY = "xops:currentThreadId";

export function useThreadManagement() {
  const dispatch = useDispatch<AppDispatch>();
  const threadId = useSelector((state: RootState) => state.copilotkit.threadId);
  const isNewThread = useSelector(
    (state: RootState) => state.copilotkit.isNewThread
  );

  // On mount: restore from sessionStorage or create a new thread
  useEffect(() => {
    const stored = sessionStorage.getItem(THREAD_STORAGE_KEY);
    if (stored) {
      dispatch(setThreadId({ threadId: stored, isNew: false }));
    } else {
      const newId = uuidv4();
      sessionStorage.setItem(THREAD_STORAGE_KEY, newId);
      dispatch(setThreadId({ threadId: newId, isNew: true }));
    }
  }, [dispatch]);

  // Persist threadId to sessionStorage whenever it changes
  useEffect(() => {
    if (threadId) {
      sessionStorage.setItem(THREAD_STORAGE_KEY, threadId);
    }
  }, [threadId]);

  const createNewThread = useCallback(() => {
    const newId = uuidv4();
    sessionStorage.setItem(THREAD_STORAGE_KEY, newId);
    dispatch(setThreadId({ threadId: newId, isNew: true }));
  }, [dispatch]);

  const loadThread = useCallback(
    (id: string) => {
      sessionStorage.setItem(THREAD_STORAGE_KEY, id);
      dispatch(setThreadId({ threadId: id, isNew: false }));
    },
    [dispatch]
  );

  return {
    threadId,
    isNewThread,
    createNewThread,
    loadThread,
  };
}
