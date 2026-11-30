import { create } from 'zustand';
import { api } from '@/services/api';
import { Analysis } from '@/types';

export interface ChatMessage {
  role: 'user' | 'assistant';
  content: string;
  analysis?: Analysis;
}

interface ChatState {
  messagesByDataset: Record<string, ChatMessage[]>;
  loadingByDataset: Record<string, boolean>;
  errorByDataset: Record<string, string>;
  selectedAnalysisByDataset: Record<string, Analysis | null>;
  historyLoadedByDataset: Record<string, boolean>;

  loadHistory: (datasetId: string, sessionId: string) => Promise<void>;
  sendMessage: (datasetId: string, question: string, sessionId: string) => Promise<Analysis | null>;
  clearChat: (datasetId: string, sessionId: string) => Promise<void>;
  setSelectedAnalysis: (datasetId: string, analysis: Analysis | null) => void;
}

export const useChatStore = create<ChatState>((set, get) => ({
  messagesByDataset: {},
  loadingByDataset: {},
  errorByDataset: {},
  selectedAnalysisByDataset: {},
  historyLoadedByDataset: {},

  loadHistory: async (datasetId, sessionId) => {
    if (!sessionId) return;
    try {
      const history = await api.chatHistory(sessionId);
      const isLoading = !!get().loadingByDataset[datasetId];
      // Do not overwrite optimistic user bubble / active in-flight request
      if (Array.isArray(history) && history.length > 0 && !isLoading) {
        const lastAssistant = [...history]
          .reverse()
          .find((m) => m.role === 'assistant' && m.analysis);
        set((state) => ({
          messagesByDataset: { ...state.messagesByDataset, [datasetId]: history },
          selectedAnalysisByDataset: {
            ...state.selectedAnalysisByDataset,
            [datasetId]: lastAssistant?.analysis ?? state.selectedAnalysisByDataset[datasetId] ?? null,
          },
        }));
      }
    } catch (err) {
      console.error('Failed to load chat history:', err);
    } finally {
      set((state) => ({
        historyLoadedByDataset: { ...state.historyLoadedByDataset, [datasetId]: true },
      }));
    }
  },

  sendMessage: async (datasetId, question, sessionId) => {
    const q = question.trim();
    if (!q || !sessionId || get().loadingByDataset[datasetId]) return null;

    set((state) => ({
      messagesByDataset: {
        ...state.messagesByDataset,
        [datasetId]: [...(state.messagesByDataset[datasetId] || []), { role: 'user', content: q }],
      },
      loadingByDataset: { ...state.loadingByDataset, [datasetId]: true },
      errorByDataset: { ...state.errorByDataset, [datasetId]: '' },
    }));

    try {
      const res = await api.chat(datasetId, q, sessionId);
      set((state) => ({
        messagesByDataset: {
          ...state.messagesByDataset,
          [datasetId]: [
            ...(state.messagesByDataset[datasetId] || []),
            { role: 'assistant', content: res.answer, analysis: res },
          ],
        },
        selectedAnalysisByDataset: { ...state.selectedAnalysisByDataset, [datasetId]: res },
        loadingByDataset: { ...state.loadingByDataset, [datasetId]: false },
      }));
      return res;
    } catch (e) {
      const msg = e instanceof Error ? e.message : 'Analysis failed';
      set((state) => ({
        errorByDataset: { ...state.errorByDataset, [datasetId]: msg },
        loadingByDataset: { ...state.loadingByDataset, [datasetId]: false },
      }));
      return null;
    }
  },

  clearChat: async (datasetId, sessionId) => {
    if (sessionId) {
      try {
        await api.clearChatHistory(sessionId);
      } catch (e) {
        console.error('Failed to clear chat history:', e);
      }
    }
    set((state) => ({
      messagesByDataset: { ...state.messagesByDataset, [datasetId]: [] },
      selectedAnalysisByDataset: { ...state.selectedAnalysisByDataset, [datasetId]: null },
      errorByDataset: { ...state.errorByDataset, [datasetId]: '' },
    }));
  },

  setSelectedAnalysis: (datasetId, analysis) => {
    set((state) => ({
      selectedAnalysisByDataset: { ...state.selectedAnalysisByDataset, [datasetId]: analysis },
    }));
  },
}));
