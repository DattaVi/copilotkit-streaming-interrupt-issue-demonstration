import { createSlice, PayloadAction } from "@reduxjs/toolkit";

export type DeploymentStatus =
  | "idle"
  | "checking"
  | "deploying"
  | "ready"
  | "failed";

export interface CopilotKitState {
  threadId: string | null;
  isNewThread: boolean;
  deploymentStatus: DeploymentStatus;
  deploymentError: string | null;
}

const initialState: CopilotKitState = {
  threadId: null,
  isNewThread: false,
  deploymentStatus: "idle",
  deploymentError: null,
};

const copilotKitSlice = createSlice({
  name: "copilotkit",
  initialState,
  reducers: {
    setThreadId(
      state,
      action: PayloadAction<{ threadId: string; isNew?: boolean }>
    ) {
      state.threadId = action.payload.threadId;
      state.isNewThread = action.payload.isNew ?? false;
    },
    setDeploymentStatus(state, action: PayloadAction<DeploymentStatus>) {
      state.deploymentStatus = action.payload;
      if (action.payload !== "failed") {
        state.deploymentError = null;
      }
    },
    setDeploymentError(state, action: PayloadAction<string>) {
      state.deploymentError = action.payload;
      state.deploymentStatus = "failed";
    },
    clearThread(state) {
      state.threadId = null;
      state.isNewThread = false;
    },
  },
});

export const {
  setThreadId,
  setDeploymentStatus,
  setDeploymentError,
  clearThread,
} = copilotKitSlice.actions;

export default copilotKitSlice.reducer;
