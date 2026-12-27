<template>
  <div
    class="project-page"
    :class="[{ resizing: isResizing, narrow: isNarrow }, `shows-${activePanel}`]"
    @click="closeWorkflowMenu"
  >

    <header class="project-header">
      <div class="header-left">
        <button class="back-btn" type="button" @click="goBack" :title="$t('ui.backToHome')" :aria-label="$t('ui.backToHome')">
          <AppLogo :show-text="false" />
        </button>
        <div class="project-title-wrapper">
          <input
            v-if="isEditingTitle"
            ref="titleInputRef"
            v-model="editingTitleValue"
            class="project-title-input"
            :style="{ width: titleInputWidth }"
            @blur="handleTitleBlur"
            @keydown.enter="handleTitleEnter"
            @keydown.escape="cancelTitleEdit"
            @compositionstart="isTitleComposing = true"
            @compositionend="isTitleComposing = false"
            @input="updateTitleInputWidth"
          />
          <h1
            v-else
            class="project-title"
            @click="startTitleEdit"
            :title="$t('ui.clickToEditProjectName')"
           dir="auto">{{ project?.name || $t('ui.untitledProject') }}</h1>
        </div>
      </div>
      <AppHeaderActions current="project" />
    </header>


    <div class="project-main">

      <div v-if="isNarrow" class="panel-tabs" role="tablist">
        <button
          v-for="panel in PANELS"
          :key="panel.id"
          type="button"
          role="tab"
          class="panel-tab"
          :aria-selected="activePanel === panel.id"
          @click="activePanel = panel.id"
        >{{ $t(panel.labelKey) }}</button>
      </div>

      <div class="project-body">

        <SourcePanel
          ref="sourcePanelRef"
          :collapsed="leftPanelCollapsed && !isNarrow"
          :width="leftPanelWidth"
          :show-preview="showSourcePreview"
          :files="files"
          :sorted-files="sortedFiles"
          :ready-files="readyFiles"
          :selected-file-ids="selectedFileIds"
          :uploading-files="uploadingFiles"
          :hovering-file-id="hoveringFileId"
          :open-menu-file-id="openMenuFileId"
          :is-all-selected="isAllSelected"
          :naming-file-ids="filesNeedingNames.map(f => f.id)"
          :previewing-file="previewingFile"
          :previewing-file-name="previewingFileName"
          :previewing-file-content="previewingFileContent"
          :preview-summary="previewSummary"
          :summary-expanded="summaryExpanded"
          :is-previewing-image="isPreviewingImage"
          :is-previewing-audio="isPreviewingAudio"
          :is-pdf-file="isPdfFile"
          :supports-raw-view="supportsRawView"
          :view-mode="viewMode"
          :is-raw-view-mode="isRawViewMode"
          :is-loading-content="isLoadingContent"
          :pdf-page-info="pdfPageInfo"
          :visible-parsed-pages="visibleParsedPages"
          :parsed-blocks-by-page="parsedBlocksByPage"
          :highlight-block-ids="highlightBlockIds"
          :audio-preview-url="audioPreviewUrl"
          :audio-transcript-groups="audioTranscriptGroups"
          :audio-speaker-count="audioSpeakerCount"
          :active-audio-block-id="activeAudioBlockId"
          :current-total-pages="currentTotalPages"
          :current-page-num="currentPageNum"
          :jump-to-page-input="jumpToPageInput"
          @toggle-collapse="isNarrow ? (activePanel = 'chat') : (leftPanelCollapsed = !leftPanelCollapsed)"
          @trigger-file-upload="triggerFileUpload"
          @toggle-select-all="toggleSelectAll"
          @set-file-selection="setFileSelection"
          @open-file-preview="openFilePreview"
          @set-hovering-file="hoveringFileId = $event"
          @toggle-file-menu="toggleFileMenu"
          @rename-file="(fileId, fileName) => openRenameModal('file', fileId, fileName)"
          @delete-file="handleDeleteFile"
          @cancel-files="handleCancelFiles"
          @delete-files="handleDeleteFiles"
          @reprocess-files="handleReprocessFiles"
          @suggest-names="openNamingDialog"
          @dismiss-naming="dismissNamingReminder"
          @toggle-file-selection="toggleFileSelection"
          @close-preview="closePreview"
          @update:summary-expanded="summaryExpanded = $event"
          @switch-view-mode="switchViewMode"
          @keyword-click="handleKeywordClick"
          @preview-scroll="handlePreviewScroll"
          @page-change="handlePdfPageChange"
          @pdf-block-click="handlePdfBlockClick"
          @pdf-clear-selection="handlePdfClearSelection"
          @pdf-loading="handlePdfLoading"
          @audio-time-update="handleAudioTimeUpdate"
          @audio-play="handleAudioPlay"
          @seek-audio-to-block="seekAudioToBlock"
          @update:jump-to-page-input="jumpToPageInput = $event"
          @jump-to-page="jumpToPage"
        />

        <div
          class="resizer left-resizer"
          :class="{ hidden: leftPanelCollapsed || isNarrow }"
          @mousedown="startResizeLeft"
        >
          <div class="resizer-line"></div>
        </div>

        <CollapsedSourceRail
          v-if="leftPanelCollapsed && !isNarrow"
          :file-count="files.length"
          @expand="leftPanelCollapsed = false"
          @trigger-file-upload="triggerFileUpload"
        />

      <ChatPanel
        ref="chatPanelRef"
        :title="displaySessionTitle"
        :is-editing-title="isEditingSessionTitle"
        :editing-title-value="editingSessionTitleValue"
        :is-streaming="isStreaming"
        :is-title-locked="isCurrentSessionTitleGenerating"
        :messages="messages"
        :has-ready-files="hasReadyFiles"
        :localized-greeting="localizedGreeting"
        :is-loading-more-messages="isLoadingMoreMessages"
        :has-more-messages="hasMoreMessages"
        :is-messages-scrollable="isMessagesScrollable"
        :is-export-selection-mode="isExportSelectionMode"
        :selected-user-message-ids="selectedUserMessageIds"
        :is-exporting-messages="isExportingMessages"
        :editing-message-id="editingMessageId"
        :editing-content="editingContent"
        :streaming-parts-count="streamingParts.length"
        :streaming-rendered="streamingRendered"
        :is-thinking="isThinking"
        :show-scroll-to-bottom="showScrollToBottom"
        :scroll-btn-bottom="scrollBtnBottom"
        :input-message="inputMessage"
        :web-search-configured="webSearchConfigured"
        :source-count="chatFileIds.length"
        :general-chat="isGeneralChat"
        :has-current-session="Boolean(currentSession)"
        :copy-toast-visible="copyToastVisible"
        :copy-toast-message="copyToastMessage"
        :is-tool-only-message="isToolOnlyMessage"
        :is-message-in-selected-conversation="isMessageInSelectedConversation"
        :is-pre-compact-message="isPreCompactMessage"
        :parse-message-content="parseMessageContent"
        :get-rendered-message="getRenderedMessage"
        :should-show-message-actions="shouldShowMessageActions"
        :is-last-assistant-message="isLastAssistantMessage"
        :format-message-time="formatMessageTime"
        @update:editing-title-value="editingSessionTitleValue = $event"
        @start-title-edit="startSessionTitleEdit"
        @save-title-edit="saveSessionTitle"
        @cancel-title-edit="cancelSessionTitleEdit"
        @create-session="handleCreateNewSession"
        @open-history="showSessionHistory = true"
        @messages-scroll="handleMessagesScroll"
        @web-citation-hover="handleWebCitationHover"
        @web-citation-leave="handleWebCitationLeave"
        @chat-area-click="handleChatAreaClick"
        @trigger-upload="triggerFileUpload"
        @toggle-conversation-selection="toggleConversationSelection"
        @update:editing-content="editingContent = $event"
        @submit-edit-message="submitEditMessage"
        @cancel-edit-message="cancelEditMessage"
        @auto-resize-edit-textarea="autoResizeEditTextarea"
        @start-edit-message="startEditMessage"
        @copy-user-message="copyUserMessage"
        @copy-message-as-text="copyMessageAsText"
        @copy-message-as-markdown="copyMessageAsMarkdown"
        @save-message-as-note="handleSaveMessageAsNote"
        @regenerate-message="regenerateMessage"
        @enter-export-mode-with-selection="enterExportModeWithSelection"
        @force-scroll-to-bottom="forceScrollToBottom"
        @toggle-select-all-user-messages="toggleSelectAllUserMessages"
        @toggle-export-selection-mode="toggleExportSelectionMode"
        @export-selected-messages="handleExportSelectedMessages"
        @update:input-message="inputMessage = $event"
        @send-enter="handleSendEnter"
        @composition-start="isComposing = true"
        @composition-end="isComposing = false"
        @auto-resize-textarea="autoResizeTextarea"
        @send-message="sendMessage"
        @stop-streaming="stopStreaming"
      />


      <div
        class="resizer right-resizer"
        :class="{ hidden: rightPanelCollapsed || isNarrow }"
        @mousedown="startResizeRight"
      >
        <div class="resizer-line"></div>
      </div>

      <ProjectRightPanel
        :right-panel-collapsed="rightPanelCollapsed && !isNarrow"
        @update:right-panel-collapsed="isNarrow ? (activePanel = 'chat') : (rightPanelCollapsed = $event)"
        v-model:toolbox-mode="toolboxMode"
        :right-panel-width="rightPanelWidth"
        :show-feature-detail="showFeatureDetail"
        :show-workflow-detail="showWorkflowDetail"
        :current-workflow="currentWorkflow"
        :workflow-features="workflowFeatures"
        :active-workflow-citation-num="activeWorkflowCitationNum"
        :active-workflow-feature-id="activeWorkflowFeatureId"
        :active-feature="activeFeature"
        :active-feature-citation-num="activeFeatureCitationNum"
        :transition-name="transitionName"
        :has-ready-files="hasReadyFiles"
        :features="features"
        :workflows="workflows"
        :highlighted-feature-id="highlightedFeatureId"
        :highlighted-workflow-id="highlightedWorkflowId"
        :format-time="formatTime"
        :format-workflow-elapsed="formatWorkflowElapsed"
        @close-workflow-detail="closeWorkflowDetail"
        @cancel-workflow="handleCancelWorkflow"
        @delete-workflow="handleDeleteWorkflow"
        @rename-workflow="(id, name) => openRenameModal('workflow', id, name)"
        @workflow-title-update="handleWorkflowTitleUpdate"
        @workflow-citation-click="handleWorkflowCitationClick"
        @clear-workflow-citation="clearWorkflowCitation"
        @workflow-step-regenerate="handleWorkflowStepRegenerate"
        @show-toast="showToast"
        @close-feature-detail="closeFeatureDetail"
        @feature-citation-click="handleFeatureCitationClick"
        @clear-feature-citation="clearFeatureCitation"
        @feature-rename="handleFeatureDetailRename"
        @open-tool-config="openToolConfig"
        @view-feature-detail="handleFeatureClick"
        @delete-feature="handleDeleteFeature"
        @rename-feature="(feature, name) => openRenameModal('feature', feature.id, name)"
        @feature-regenerate="confirmRegenerateFeature"
        @feature-edit-note="openNoteEditorForActiveFeature"
        @add-note="openNoteEditor"
        @web-imported="handleWebImported"
        @ask-in-chat="handleAskInChat"
        @open-workflow-config="openWorkflowConfig"
        @view-workflow-detail="viewWorkflowDetail"
      />
      </div>


      <footer class="project-footer">
        {{ $t('ui.aiMayMakeMistakesVerifyImportant') }}
      </footer>
    </div>


    <ConfirmDialog
      v-model:visible="confirmDialog.visible"
      :title="confirmDialog.title"
      :message="confirmDialog.message"
      :type="confirmDialog.type"
      :confirm-text="confirmDialog.confirmText"
      :cancel-text="confirmDialog.cancelText"
      @confirm="confirmDialog.onConfirm"
      @cancel="confirmDialog.onCancel"
    />


    <FeatureConfigModal
      v-model:visible="featureConfigDialog.visible"
      :title="featureConfigDialog.title"
      :message="featureConfigDialog.message"
      :files="files"
      :selected-file-ids="featureConfigDialog.selectedFileIds"
      :initial-prompt="featureConfigDialog.prompt"
      :confirm-text="featureConfigDialog.confirmText"
      :cancel-text="featureConfigDialog.cancelText"
      @confirm="handleFeatureConfigConfirm"
      @cancel="closeFeatureConfigDialog"
    />


    <UploadSourceModal
      :visible="showUploadModal"
      :current-file-count="files.length"
      :max-file-count="sourceMaxFileCount"
      :is-uploading="isUploading"
      :project-id="projectId"
      @close="showUploadModal = false"
      @upload-files="handleUploadFiles"
      @insert-text="handleInsertText"
      @web-imported="handleWebImported"
      @deep-research-started="handleDeepResearchStarted"
    />

    <NoteEditorModal
      :visible="noteEditor.visible"
      :is-editing="noteEditor.featureId !== null"
      :initial-title="noteEditor.title"
      :initial-content="noteEditor.content"
      :saving="noteEditor.saving"
      @close="closeNoteEditor"
      @submit="submitNoteEditor"
    />

    <ToolConfigModal
      :visible="toolConfigModal.visible"
      :tool-type="toolConfigModal.toolType"
      :tool-title="toolConfigModal.toolTitle"
      :description="toolConfigModal.description"
      :hint="toolConfigModal.hint"
      :builtin-prompt="toolConfigModal.builtinPrompt"
      :prompt-placeholder="toolConfigModal.promptPlaceholder"
      :hide-prompt="toolConfigModal.hidePrompt"
      :files="files"
      :selected-file-ids="selectedFileIds"
      @close="closeToolConfig"
      @confirm="handleToolConfigConfirm"
    />


    <WorkflowConfigModal
      :visible="workflowConfigModal.visible"
      :modal-title="t(activeWorkflowPreset.titleKey)"
      :description="t(activeWorkflowPreset.descriptionKey)"
      :hint="t(activeWorkflowPreset.hintKey)"
      :builtin-prompt="activeWorkflowPresetPrompt"
      :prompt-placeholder="t(activeWorkflowPreset.promptPlaceholderKey)"
      :preset-key="workflowConfigModal.presetKey"
      :files="files"
      :selected-file-ids="selectedFileIds"
      @close="closeWorkflowConfig"
      @confirm="handleWorkflowConfigConfirm"
    />


    <SourceNamingDialog
      :visible="namingDialog.visible"
      :files="namingDialogFiles"
      :saving="namingDialog.saving"
      @close="closeNamingDialog"
      @confirm="confirmSourceNames"
    />

    <RenameModal
      v-model:visible="renameModal.visible"
      :title="renameModal.type === 'file' ? t('ui.renameFile') : t('ui.rename')"
      :placeholder="renameModal.type === 'file' ? t('ui.enterANewFileName') : t('ui.editTitlePlaceholder')"
      :initial-value="renameModal.name"
      :saving="renameModal.saving"
      @confirm="handleRenameConfirm"
    />


    <ConfirmDialog
      v-model:visible="finalizeConfirmVisible"
      type="warning"
      :title="t('ui.confirmFinalization')"
      :message="t('ui.markThisWorkflowAsFinalAfterFinalizationThe')"
      :confirm-text="t('ui.confirmFinalization')"
      :cancel-text="t('ui.cancel')"
      @confirm="executeFinalizeWorkflow"
    />


    <WebCitationTooltip
      :visible="webCitationTooltip.visible"
      :x="webCitationTooltip.x"
      :y="webCitationTooltip.y"
      :title="webCitationTooltip.title"
      :url="webCitationTooltip.url"
      :snippet="webCitationTooltip.snippet"
      :source="webCitationTooltip.source"
      :date="webCitationTooltip.date"
      :favicon="webCitationTooltip.favicon"
      @close="webCitationTooltip.visible = false"
    />


    <SessionHistoryPanel
      :visible="showSessionHistory"
      :sessions="sessions"
      :current-session-id="currentSession?.id || null"
      @close="showSessionHistory = false"
      @select="handleSwitchSession"
      @delete="handleDeleteSession"
    />


    <SourceBlockCopyPanel
      :visible="copyPanelVisible"
      :block="selectedPdfBlock"
      :position="copyPanelPosition"
      @copy="copySelectedBlockText"
      @close="clearSelectedBlock"
    />


    <Toast :visible="toastVisible" :message="toastMessage" :type="toastType" />

  </div>
</template>

<script setup lang="ts">
import { displaySessionTitle as displaySessionTitleText, isPlaceholderSessionTitle } from '../utils/sessionTitle'
import { ref, reactive, onMounted, onUnmounted, nextTick, watch, computed } from 'vue'
import { openExternalUrl, safeImageSrc } from '../utils/sanitize'
import { useRoute, useRouter } from 'vue-router'
import 'katex/dist/katex.min.css'
import ConfirmDialog from '../components/common/ConfirmDialog.vue'
import FeatureConfigModal from '../components/common/FeatureConfigModal.vue'
import UploadSourceModal from '../components/common/UploadSourceModal.vue'
import ToolConfigModal from '../components/common/ToolConfigModal.vue'
import NoteEditorModal from '../components/common/NoteEditorModal.vue'
import WorkflowConfigModal from '../components/common/WorkflowConfigModal.vue'
import ProjectRightPanel from '../components/project/ProjectRightPanel.vue'
import ChatPanel from '../components/project/chat/ChatPanel.vue'
import CollapsedSourceRail from '../components/project/source/CollapsedSourceRail.vue'
import SourceBlockCopyPanel from '../components/project/source/SourceBlockCopyPanel.vue'
import SourcePanel from '../components/project/source/SourcePanel.vue'
import SessionHistoryPanel from '../components/SessionHistoryPanel.vue'
import AppLogo from '../components/common/AppLogo.vue'
import AppHeaderActions from '../components/common/AppHeaderActions.vue'
import { useChatScroll } from '../composables/useChatScroll'
import { useMessageRendering } from '../composables/useMessageRendering'
import { useNarrowScreen } from '../composables/useNarrowScreen'
import { usePanelResize } from '../composables/usePanelResize'
import { useMessageExportSelection } from '../composables/useMessageExportSelection'
import {
  getProject,
  getSessions,
  createSession,
  getSession,
  deleteSession,
  updateSessionTitle,
  generateSessionTitle,
  checkPreflight,
  type AgentRole,
  type FeatureStartedData,
  type WorkflowStartedData,
  updateProject,
  type WorkflowContentFeature,
} from '../services/api'
import type { Project, Session, Message, ToolExecuting, FeatureCitationRefPart } from '../types'
import RenameModal from '../components/common/RenameModal.vue'
import SourceNamingDialog from '../components/common/SourceNamingDialog.vue'
import WebCitationTooltip from '../components/common/WebCitationTooltip.vue'
import Toast from '../components/common/Toast.vue'
import { t } from '../i18n'
import { formatMessageTimestamp, formatRelativeTime } from '../utils/format'
import { requestErrorMessage } from '../utils/requestError'
import { useChatTurns } from './projectPage/useChatTurns'
import { useProjectFeatures } from './projectPage/useProjectFeatures'
import { useProjectSourceFiles } from './projectPage/useProjectSourceFiles'
import { useProjectWorkflows } from './projectPage/useProjectWorkflows'
import { useSourcePreview } from './projectPage/useSourcePreview'

const route = useRoute()
const router = useRouter()
const projectId = route.params.id as string
type ToolboxMode = 'tools' | 'analysis' | 'oneclick'
const toolboxModeStorageKey = `project:${projectId}:toolboxMode`

const project = ref<Project | null>(null)
const sessions = ref<Session[]>([])
const currentSession = ref<Session | null>(null)
const messages = ref<Message[]>([])

// Phones, tablets and narrow windows show one panel at a time, chosen with tabs.
const PANELS = [
  { id: 'sources', labelKey: 'ui.panelSources' },
  { id: 'chat', labelKey: 'ui.panelChat' },
  { id: 'studio', labelKey: 'ui.panelTools' },
] as const
const isNarrow = useNarrowScreen()
const activePanel = ref<(typeof PANELS)[number]['id']>('chat')

const leftPanelCollapsed = ref(false)
const rightPanelCollapsed = ref(false)
const leftPanelWidth = ref(400)
const rightPanelWidth = ref(500)

let handleDeletedSourceFile: ((fileId: string) => void) | null = null

const {
  files,
  sortedFiles,
  readyFiles,
  hasReadyFiles,
  selectedFileIds,
  hoveringFileId,
  openMenuFileId,
  showUploadModal,
  isUploading,
  uploadingFiles,
  isAllSelected,
  maxFileCount: sourceMaxFileCount,
  loadFiles,
  toggleFileSelection,
  toggleSelectAll,
  setFileSelection,
  triggerFileUpload,
  handleUploadFiles,
  handleInsertText,
  handleWebImported,
  stopFilePolling,
  handleDeleteFile,
  handleCancelFiles,
  handleDeleteFiles,
  handleReprocessFiles,
  filesNeedingNames,
  namingDialog,
  namingDialogFiles,
  openNamingDialog,
  closeNamingDialog,
  dismissNamingReminder,
  confirmSourceNames,
  renameFile,
  toggleFileMenu,
  handleClickOutside,
} = useProjectSourceFiles({
  projectId,
  showToast,
  showConfirm,
  onFileDeleted: (fileId) => handleDeletedSourceFile?.(fileId),
})

const {
  sourcePanelRef,
  isPreviewMode,
  previewingFileContent,
  previewingFileName,
  previewingFile,
  highlightBlockIds,
  activeAudioBlockId,
  isLoadingContent,
  summaryExpanded,
  isPdfFile,
  supportsRawView,
  viewMode,
  pdfPageInfo,
  currentPageNum,
  jumpToPageInput,
  selectedPdfBlock,
  copyPanelVisible,
  copyPanelPosition,
  isRawViewMode,
  parsedBlocksByPage,
  visibleParsedPages,
  currentTotalPages,
  isPreviewingImage,
  isPreviewingAudio,
  audioPreviewUrl,
  audioTranscriptGroups,
  audioSpeakerCount,
  previewSummary,
  showSourcePreview,
  previewMinWidth,
  clearSourceHighlights,
  clearSelectedBlock,
  handlePdfPageChange,
  handlePdfLoading,
  handlePdfBlockClick,
  handlePdfClearSelection,
  copySelectedBlockText,
  openFilePreview,
  parseOptionalInt,
  openImageCitationSource,
  handleAudioPlay,
  handleAudioTimeUpdate,
  seekAudioToBlock,
  switchViewMode,
  closePreview,
  jumpToPage,
  handlePreviewScroll,
  handleSourceFileDeleted,
} = useSourcePreview({
  files,
  leftPanelWidth,
  copyTextToClipboard,
  showToast,
})

handleDeletedSourceFile = handleSourceFileDeleted

// A citation or a source was opened: bring the panel it appears in to the front.
watch([showSourcePreview, highlightBlockIds, previewingFile], ([isOpen, blocks, file], [wasOpen, oldBlocks, oldFile]) => {
  if (isOpen && (!wasOpen || file !== oldFile || (blocks !== oldBlocks && blocks.length > 0))) activePanel.value = 'sources'
})
void sourcePanelRef


const totalMessages = ref(0)
const messagesOffset = ref(0)
const hasMoreMessages = ref(false)
const isLoadingMoreMessages = ref(false)
const MESSAGES_PAGE_SIZE = 50

/** Sources the chat may use: the ready files ticked in the Sources panel. */
const chatFileIds = computed(() => {
  const selected = new Set(selectedFileIds.value)
  return readyFiles.value.filter(file => selected.has(file.id)).map(file => file.id)
})

/** Nothing ticked in the Sources panel: the chat answers from general knowledge, without citations. */
const isGeneralChat = computed(() => chatFileIds.value.length === 0)
const webSearchConfigured = ref(false)
const agentRole = ref<AgentRole>('default')

const {
  isStreaming,
  isThinking,
  streamingParts,
  streamingElapsedMs,
  ask,
  askAgain,
  stop: stopStreaming,
  discard: discardAnswer,
  loadSession: loadChatSession,
} = useChatTurns({
  messages,
  currentSession,
  fileIds: () => chatFileIds.value,
  webSearch: () => webSearchConfigured.value,
  agentRole: () => agentRole.value,
  onTools: (tools) => tools.forEach(handleToolExecutingSideEffects),
  onWorkflowStarted: (data) => void handleWorkflowStarted(data),
  onFeatureStarted: (data) => void handleFeatureStarted(data),
  onFinishedElsewhere: (title, failed) => {
    const chat = displaySessionTitleText(title)
    showToast(t(failed ? 'ui.answerFailedInChat' : 'ui.answerReadyInChat', { title: chat }), failed ? 'warning' : 'info', 5000)
  },
})
const {
  isExportSelectionMode,
  selectedUserMessageIds,
  isExportingMessages,
  toggleExportSelectionMode,
  enterExportModeWithSelection,
  isMessageInSelectedConversation,
  toggleConversationSelection,
  toggleSelectAllUserMessages,
  handleExportSelectedMessages,
} = useMessageExportSelection({
  messages,
  currentSession,
  isStreaming,
  showToast,
})

const isEditingTitle = ref(false)
const editingTitleValue = ref('')
const titleInputRef = ref<HTMLInputElement | null>(null)
const isTitleComposing = ref(false)
const titleInputWidth = ref('120px')


const isEditingSessionTitle = ref(false)
const editingSessionTitleValue = ref('')
const generatingSessionTitleId = ref<string | null>(null)

const isCurrentSessionTitleGenerating = computed(() => {
  if (!currentSession.value) return false
  return generatingSessionTitleId.value === currentSession.value.id ||
    currentSession.value.title_generation_status === 'generating'
})

const displaySessionTitle = computed(() => {
  if (isCurrentSessionTitleGenerating.value) return t('ui.generatingTitle2')
  return displaySessionTitleText(currentSession.value?.title)
})

function shouldGenerateTitleForCurrentTurn(): boolean {
  if (!currentSession.value || isCurrentSessionTitleGenerating.value) return false
  return totalMessages.value === 0 &&
    messages.value.length === 0 &&
    isPlaceholderSessionTitle(currentSession.value.title)
}

function getSelectedSessionTitleFileNames(): string[] {
  if (selectedFileIds.value.length === 0) return []

  const selectedIds = new Set(selectedFileIds.value)
  return files.value
    .filter(file => selectedIds.has(file.id))
    .map(file => file.file_name)
    .filter(Boolean)
}

function updateSessionTitleState(
  sessionId: string,
  title?: string | null,
  status?: Session['title_generation_status']
) {
  if (currentSession.value?.id === sessionId) {
    if (title) currentSession.value.title = title
    if (status !== undefined) currentSession.value.title_generation_status = status
  }

  const idx = sessions.value.findIndex(s => s.id === sessionId)
  if (idx !== -1 && sessions.value[idx]) {
    if (title) sessions.value[idx]!.title = title
    if (status !== undefined) sessions.value[idx]!.title_generation_status = status
  }
}

async function generateTitleForSession(sessionId: string, question: string, fileNames: string[]) {
  if (generatingSessionTitleId.value === sessionId) return

  generatingSessionTitleId.value = sessionId
  isEditingSessionTitle.value = false
  editingSessionTitleValue.value = ''
  updateSessionTitleState(sessionId, null, 'generating')

  try {
    const result = await generateSessionTitle(sessionId, {
      question,
      file_names: fileNames,
    })
    updateSessionTitleState(
      sessionId,
      result.title,
      result.title_generation_status || (result.generated ? 'generated' : 'idle')
    )
  } catch (error) {
    console.warn('Failed to generate session title:', error)
    updateSessionTitleState(sessionId, null, 'failed')
  } finally {
    if (generatingSessionTitleId.value === sessionId) {
      generatingSessionTitleId.value = null
    }
  }
}


const showSessionHistory = ref(false)


const GREETING_KEYS = [
  'ui.askAboutYourSources',
  'ui.whatWouldYouLikeToTalkAboutToday',
  'ui.hiYouAreHere',
] as const
const randomGreetingKey = ref<(typeof GREETING_KEYS)[number]>(
  GREETING_KEYS[Math.floor(Math.random() * GREETING_KEYS.length)] ?? GREETING_KEYS[0],
)
const localizedGreeting = computed(() => t(randomGreetingKey.value))


const inputMessage = ref('')
const editingMessageId = ref<string | null>(null)
const editingContent = ref('')
const chatPanelRef = ref<InstanceType<typeof ChatPanel> | null>(null)
const editTextareaRef = computed<HTMLTextAreaElement[]>(() => chatPanelRef.value?.editTextareaElements ?? [])

const isComposing = ref(false)

const messagesRef = computed<HTMLDivElement | null>(() => chatPanelRef.value?.messagesElement ?? null)
const textareaRef = computed<HTMLTextAreaElement | null>(() => chatPanelRef.value?.textareaElement ?? null)
const inputWrapperRef = computed<HTMLDivElement | null>(() => chatPanelRef.value?.inputWrapperElement ?? null)

const {
  isMessagesScrollable,
  isUserScrolling,
  showScrollToBottom,
  scrollBtnBottom,
  autoResizeTextarea,
  resetTextareaHeight,
  scrollToBottom,
  forceScrollToBottom,
  handleMessagesScroll,
} = useChatScroll({
  messages,
  streamingParts,
  messagesRef,
  textareaRef,
  inputWrapperRef,
  hasMoreMessages,
  isLoadingMoreMessages,
  loadOlderMessages,
})

const {
  streamingRendered,
  getRenderedMessage,
  getMessageTextContent,
  isToolOnlyMessage,
  parseMessageContent,
  handleThinkingToggleClick,
} = useMessageRendering({
  messages,
  streamingParts,
  streamingElapsedMs,
})


const webCitationTooltip = reactive({
  visible: false,
  x: 0,
  y: 0,
  title: '',
  url: '',
  snippet: '',
  source: '',
  date: '',
  favicon: ''
})


const activeChatCitationNum = ref<number | null>(null)
const activeFeatureCitationNum = ref<number | null>(null)
const REPORT_MIN_WIDTH = 700
const rightPanelWidthBeforeReport = ref<number | null>(null)


const {
  features,
  activeFeature,
  showFeatureDetail,
  pollingFeatureIds,
  toolConfigModal,
  loadFeatures,
  startFeaturePolling,
  stopFeaturePolling,
  openToolConfig,
  closeToolConfig,
  handleToolConfigConfirm,
  closeFeatureDetail,
  renameFeatureTitle,
  handleFeatureDetailRename,
  handleFeatureClick,
  handleDeleteFeature,
  noteEditor,
  saveMessageAsNote,
  openNoteEditor,
  openNoteEditorForActiveFeature,
  closeNoteEditor,
  submitNoteEditor,
  regenerateActiveFeature,
  handleDeepResearchStarted,
} = useProjectFeatures({
  projectId,
  readyFiles,
  hasReadyFiles,
  rightPanelWidth,
  rightPanelWidthBeforeReport,
  reportMinWidth: REPORT_MIN_WIDTH,
  showToast,
  showConfirm,
  openRenameModal,
})


const {
  workflowConfigModal,
  activeWorkflowPreset,
  activeWorkflowPresetPrompt,
  workflows,
  currentWorkflow,
  workflowFeatures,
  showWorkflowDetail,
  activeWorkflowCitationNum,
  activeWorkflowFeatureId,
  featureConfigDialog,
  finalizeConfirmVisible,
  openWorkflowConfig,
  closeWorkflowConfig,
  handleWorkflowConfigConfirm,
  stopWorkflowPolling,
  startWorkflowPolling,
  startWorkflowElapsedTimer,
  stopWorkflowElapsedTimer,
  loadWorkflows,
  viewWorkflowDetail,
  refreshWorkflowDetail,
  closeWorkflowMenu,
  closeFeatureConfigDialog,
  handleWorkflowStepRegenerate,
  handleFeatureConfigConfirm,
  closeWorkflowDetail,
  clearWorkflowCitation: clearWorkflowCitationState,
  handleDeleteWorkflow,
  handleCancelWorkflow,
  executeFinalizeWorkflow,
  renameWorkflowTitle,
  handleWorkflowTitleUpdate,
  handleWorkflowVisibilityChange,
  formatWorkflowElapsed,
} = useProjectWorkflows({
  projectId,
  hasReadyFiles,
  rightPanelWidth,
  rightPanelWidthBeforeReport,
  reportMinWidth: REPORT_MIN_WIDTH,
  showToast,
  showConfirm,
  openRenameModal,
})


const renameModal = reactive({
  visible: false,
  type: 'file' as 'file' | 'feature' | 'workflow',
  id: '',
  name: '',
  saving: false
})


async function handleFeatureCitationClick(part: FeatureCitationRefPart) {

  activeChatCitationNum.value = null
  activeWorkflowCitationNum.value = null
  activeFeatureCitationNum.value = part.display_num


  const citationMeta = activeFeature.value?.citations?.[part.citation_id]
  const citationType = citationMeta?.type


  if (citationType === 'image' || citationType === 'pdf_image') {
    const fileId = citationMeta?.file_id

    if (fileId) {
      await openImageCitationSource({
        fileId,
        fileName: citationMeta?.file_name || '',
        imageName: citationMeta?.image_name,
        imageIndex: citationMeta?.image_index,
        page: citationMeta?.page
      })
    }
    return
  }


  const segmentId = part.segment_id || citationMeta?.segment_id
  if (!segmentId) return


  const fileIdFromSegment = segmentId.split('_s_')[0]!


  const file = files.value.find(f => f.id === fileIdFromSegment)

  if (file) {

    await openFilePreview(fileIdFromSegment, segmentId)
  }
}


function clearFeatureCitation() {
  activeFeatureCitationNum.value = null
  clearSourceHighlights()
}


function clearWorkflowCitation() {
  clearWorkflowCitationState()
  clearSourceHighlights()
}


const toastVisible = ref(false)
const toastMessage = ref('')
const toastType = ref<'success' | 'error' | 'info' | 'warning'>('success')
let toastTimer: ReturnType<typeof setTimeout> | null = null

function showToast(message: string, type: 'success' | 'error' | 'info' | 'warning' = 'success', duration = 3000) {
  toastMessage.value = message
  toastType.value = type
  toastVisible.value = true
  if (toastTimer) {
    clearTimeout(toastTimer)
  }
  toastTimer = setTimeout(() => {
    toastVisible.value = false
  }, duration)
}

async function copyTextToClipboard(text: string) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return
    }
  } catch (error) {
    console.warn('Clipboard API failed, falling back to execCommand:', error)
  }

  const textarea = document.createElement('textarea')
  textarea.value = text
  textarea.setAttribute('readonly', '')
  textarea.style.position = 'fixed'
  textarea.style.top = '0'
  textarea.style.left = '0'
  textarea.style.width = '1px'
  textarea.style.height = '1px'
  textarea.style.opacity = '0'
  textarea.style.pointerEvents = 'none'

  const selection = document.getSelection()
  const selectedRange = selection && selection.rangeCount > 0
    ? selection.getRangeAt(0)
    : null

  document.body.appendChild(textarea)
  textarea.focus()
  textarea.select()
  textarea.setSelectionRange(0, textarea.value.length)

  const copied = document.execCommand('copy')
  document.body.removeChild(textarea)

  if (selectedRange && selection) {
    selection.removeAllRanges()
    selection.addRange(selectedRange)
  }

  if (!copied) {
    throw new Error('Fallback copy command was not accepted')
  }
}


watch(activeChatCitationNum, (newNum, oldNum) => {

  if (oldNum !== null) {
    const oldElements = document.querySelectorAll(`.assistant-content .inline-citation[data-display-num="${oldNum}"]`)
    oldElements.forEach(el => el.classList.remove('active'))
  }

  if (newNum !== null) {
    const newElements = document.querySelectorAll(`.assistant-content .inline-citation[data-display-num="${newNum}"]`)
    newElements.forEach(el => el.classList.add('active'))
  }
})


const clickedCitationElement = ref<HTMLElement | null>(null)
const clickedCitationTop = ref<number>(0)


function getInitialToolboxMode(): ToolboxMode {
  const cached = localStorage.getItem(toolboxModeStorageKey)
  return cached === 'tools' || cached === 'analysis' || cached === 'oneclick' ? cached : 'tools'
}

const toolboxMode = ref<ToolboxMode>(getInitialToolboxMode())
const highlightedFeatureId = ref<string | null>(null)
const highlightedWorkflowId = ref<string | null>(null)
let highlightTimer: ReturnType<typeof setTimeout> | null = null


const transitionName = ref('slide-left')

function highlightGeneratedTask(type: 'feature' | 'workflow', id: string) {
  if (highlightTimer) {
    clearTimeout(highlightTimer)
    highlightTimer = null
  }
  highlightedFeatureId.value = type === 'feature' ? id : null
  highlightedWorkflowId.value = type === 'workflow' ? id : null
  highlightTimer = setTimeout(() => {
    highlightedFeatureId.value = null
    highlightedWorkflowId.value = null
    highlightTimer = null
  }, 8000)
}

async function handleFeatureStarted(data: FeatureStartedData) {
  showQuickToolResults()
  await loadFeatures()
  if (data.feature_id) {
    pollingFeatureIds.value.add(data.feature_id)
    startFeaturePolling()
    highlightGeneratedTask('feature', data.feature_id)
  }
}

async function handleWorkflowStarted(data: WorkflowStartedData) {
  toolboxMode.value = 'oneclick'
  rightPanelCollapsed.value = false
  await loadWorkflows()
  if (data.workflow_id) {
    startWorkflowPolling(data.workflow_id)
    highlightGeneratedTask('workflow', data.workflow_id)
  }
}

function handleToolExecutingSideEffects(tool: ToolExecuting) {
  if (tool.name === 'create_feature_generation') {
    showQuickToolResults()
    loadFeatures()
    return
  }

  if (tool.name === 'create_workflow_generation') {
    toolboxMode.value = 'oneclick'
    rightPanelCollapsed.value = false
    loadWorkflows()
    return
  }

  if (tool.name === 'regenerate_generation_step') {
    setTimeout(() => {
      loadWorkflows()
      if (currentWorkflow.value) {
        const workflowId = currentWorkflow.value.id
        refreshWorkflowDetail(workflowId)
      }
    }, 500)
  }
}

const TOOLBOX_TAB_ORDER: ToolboxMode[] = ['tools', 'analysis', 'oneclick']

watch(() => toolboxMode.value, (newVal, oldVal) => {
  localStorage.setItem(toolboxModeStorageKey, newVal)
  // Slide in the direction of the tab that was chosen.
  transitionName.value = TOOLBOX_TAB_ORDER.indexOf(newVal) < TOOLBOX_TAB_ORDER.indexOf(oldVal)
    ? 'slide-right'
    : 'slide-left'
})

/** Both quick-tool tabs list every result and note; only switch away from the reports tab. */
function showQuickToolResults() {
  if (toolboxMode.value === 'oneclick') toolboxMode.value = 'tools'
  rightPanelCollapsed.value = false
}


const isResizing = ref(false)
const resizingSide = ref<'left' | 'right' | null>(null)


const { startResize: startResizeLeft } = usePanelResize({
  width: leftPanelWidth,
  isResizing,
  resizingSide,
  side: 'left',
  getConstraints: () => ({
    minWidth: isPreviewMode.value ? 500 : 200,
    maxWidth: isPreviewMode.value ? 900 : 600
  })
})

const { startResize: startResizeRight } = usePanelResize({
  width: rightPanelWidth,
  isResizing,
  resizingSide,
  side: 'right',
  getConstraints: () => ({
    minWidth: 280,
    maxWidth: (showFeatureDetail.value || showWorkflowDetail.value) ? 900 : 600
  })
})


const confirmDialog = reactive({
  visible: false,
  title: '',
  message: '',
  type: 'warning' as 'info' | 'warning' | 'danger',
  confirmText: t('ui.ok'),
  cancelText: t('ui.cancel'),
  onConfirm: () => {},
  onCancel: () => {}
})

function showConfirm(options: {
  title: string
  message: string
  type?: 'info' | 'warning' | 'danger'
  confirmText?: string
  cancelText?: string
}): Promise<boolean> {
  return new Promise((resolve) => {
    confirmDialog.title = options.title
    confirmDialog.message = options.message
    confirmDialog.type = options.type || 'warning'
    confirmDialog.confirmText = options.confirmText || t('ui.ok')
    confirmDialog.cancelText = options.cancelText || t('ui.cancel')
    confirmDialog.onConfirm = () => resolve(true)
    confirmDialog.onCancel = () => resolve(false)
    confirmDialog.visible = true
  })
}

function handleVisibilityChange() {
  if (document.visibilityState === 'visible') {
    handleWorkflowVisibilityChange()
  }
}

onMounted(async () => {
  await loadProject()
  await loadToolCapabilities()
  await loadFiles()
  await loadOrCreateSession()

  await loadFeatures()

  await loadWorkflows()

  document.addEventListener('click', handleClickOutside)

  document.addEventListener('click', handleCitationClickEvent)

  document.addEventListener('visibilitychange', handleVisibilityChange)

  startWorkflowElapsedTimer()
})


onUnmounted(() => {
  document.removeEventListener('click', handleClickOutside)
  document.removeEventListener('click', handleCitationClickEvent)
  document.removeEventListener('visibilitychange', handleVisibilityChange)

  stopFilePolling()
  stopFeaturePolling()
  stopWorkflowPolling()
  stopWorkflowElapsedTimer()
  if (highlightTimer) {
    clearTimeout(highlightTimer)
    highlightTimer = null
  }
})

async function handleCitationClickEvent(event: MouseEvent) {
  const target = event.target as HTMLElement

  if (handleThinkingToggleClick(target)) {
    return
  }


  const citationEl = target.classList.contains('inline-citation')
    ? target
    : target.closest('.inline-citation') as HTMLElement | null
  if (citationEl) {


    const isInChatArea = citationEl.closest('.chat-messages') !== null
    if (!isInChatArea) return

    const citationType = citationEl.dataset.citationType

    if (citationType === 'web') {

      const url = citationEl.dataset.url
      openExternalUrl(url)
    } else if (citationType === 'image') {

      const fileId = citationEl.dataset.fileId || ''
      const fileName = citationEl.dataset.file || ''
      const imageName = citationEl.dataset.imageName || ''
      const imageIndexStr = citationEl.dataset.imageIndex || ''
      const pageStr = citationEl.dataset.page || ''

      if (fileId) {
        await openImageCitationSource({
          fileId,
          fileName,
          imageName: imageName || undefined,
          imageIndex: parseOptionalInt(imageIndexStr),
          page: parseOptionalInt(pageStr)
        })
      }
    } else {

      const segmentId = citationEl.dataset.segmentId
      const displayNum = parseInt(citationEl.dataset.displayNum || citationEl.textContent || '0', 10)

      if (segmentId) {

        activeFeatureCitationNum.value = null
        activeWorkflowCitationNum.value = null
        activeChatCitationNum.value = displayNum


        const parts = segmentId.split('_s_')
        const fileId = parts[0]

        if (fileId) {

          const willExpand = !isPreviewMode.value && leftPanelWidth.value < previewMinWidth

          if (willExpand) {

            clickedCitationElement.value = citationEl
            clickedCitationTop.value = citationEl.getBoundingClientRect().top
            startPositionTracking()
          }

          await openFilePreview(fileId, segmentId)

          if (willExpand) {

            setTimeout(() => {
              stopPositionTracking()
            }, 250)
          }
        }
      }
    }
  }
}


function clearCitationHighlight() {
  activeChatCitationNum.value = null
  activeFeatureCitationNum.value = null
  activeWorkflowCitationNum.value = null
  activeWorkflowFeatureId.value = null

  clearSourceHighlights()
}


function handleChatAreaClick(event: MouseEvent) {
  const target = event.target as HTMLElement

  if (target.closest('.inline-citation')) {
    return
  }

  clearCitationHighlight()

  clearSelectedBlock()
}


function handleWebCitationHover(event: MouseEvent) {
  const target = event.target as HTMLElement
  const citationEl = target.classList.contains('web-citation')
    ? target
    : target.closest('.web-citation') as HTMLElement | null

  if (citationEl && citationEl.dataset.citationType === 'web') {
    const rect = citationEl.getBoundingClientRect()
    webCitationTooltip.x = rect.left + rect.width / 2
    webCitationTooltip.y = rect.top
    webCitationTooltip.title = citationEl.dataset.title || ''
    webCitationTooltip.url = citationEl.dataset.url || ''
    webCitationTooltip.snippet = citationEl.dataset.snippet || ''
    webCitationTooltip.source = citationEl.dataset.source || ''
    webCitationTooltip.date = citationEl.dataset.date || ''
    webCitationTooltip.favicon = safeImageSrc(citationEl.dataset.favicon)
    webCitationTooltip.visible = true
  }
}

function handleWebCitationLeave(event: MouseEvent) {
  const relatedTarget = event.relatedTarget as HTMLElement | null

  if (relatedTarget?.closest('.web-citation-tooltip')) return

  if (relatedTarget?.closest('.web-citation')) return
  webCitationTooltip.visible = false
}


let positionTrackingId: number | null = null

function startPositionTracking() {
  const track = () => {
    if (!clickedCitationElement.value || !messagesRef.value) {
      stopPositionTracking()
      return
    }

    const currentTop = clickedCitationElement.value.getBoundingClientRect().top
    const diff = currentTop - clickedCitationTop.value

    if (Math.abs(diff) > 0.5) {
      messagesRef.value.scrollTop += diff
    }

    positionTrackingId = requestAnimationFrame(track)
  }

  positionTrackingId = requestAnimationFrame(track)
}

function stopPositionTracking() {
  if (positionTrackingId !== null) {
    cancelAnimationFrame(positionTrackingId)
    positionTrackingId = null
  }
  clickedCitationElement.value = null
  clickedCitationTop.value = 0
}

async function loadProject() {
  try {
    const data = await getProject(projectId)
    project.value = data
  } catch (error) {
    console.error('Failed to load project:', error)
    showToast(requestErrorMessage(error, t('ui.projectLoadFailed')), 'error', 5000)
  }
}

async function loadToolCapabilities() {
  try {
    const preflight = await checkPreflight()
    webSearchConfigured.value = !!preflight.web_search_ready
  } catch (error) {
    console.error('Failed to load tool capabilities:', error)
    webSearchConfigured.value = false
  }
}

async function loadOrCreateSession() {
  try {
    const response = await getSessions(projectId)
    sessions.value = response.sessions

    if (response.sessions[0]) {
      showSession(await loadChatSession(response.sessions[0].id, MESSAGES_PAGE_SIZE))
    } else {
      showSession(await createSession(projectId))
    }
  } catch (error) {
    console.error('Failed to load session:', error)
    showToast(requestErrorMessage(error, t('ui.chatLoadFailed')), 'error', 5000)
  }
}

/** Make a chat the open one, with the messages that came with it. */
function showSession(session: Session & { total_messages?: number; raw_fetched?: number }) {
  currentSession.value = session
  messages.value = session.messages || []
  totalMessages.value = session.total_messages || 0
  messagesOffset.value = session.raw_fetched ?? session.messages?.length ?? 0
  hasMoreMessages.value = messagesOffset.value < totalMessages.value
}


async function loadOlderMessages() {
  if (!currentSession.value || isLoadingMoreMessages.value || !hasMoreMessages.value) {
    return
  }

  isLoadingMoreMessages.value = true

  try {
    const session = await getSession(
      currentSession.value.id,
      MESSAGES_PAGE_SIZE,
      messagesOffset.value
    )

    const olderMessages = session.messages || []
    if (olderMessages.length > 0) {

      const existingIds = new Set(messages.value.map(m => m.id))


      const newMessages = olderMessages.filter(m => !existingIds.has(m.id))

      if (newMessages.length > 0) {

        const container = messagesRef.value
        const previousScrollHeight = container?.scrollHeight || 0


        messages.value = [...newMessages, ...messages.value]


        await nextTick()
        if (container) {
          const newScrollHeight = container.scrollHeight
          container.scrollTop = newScrollHeight - previousScrollHeight
        }


        messagesOffset.value += session.raw_fetched ?? olderMessages.length
        hasMoreMessages.value = messagesOffset.value < totalMessages.value
      } else {

        hasMoreMessages.value = false
      }
    } else {
      hasMoreMessages.value = false
    }
  } catch (error) {
    console.error('Failed to load older messages:', error)
  } finally {
    isLoadingMoreMessages.value = false
  }
}

function handleKeywordClick(keyword: string) {
  if (!currentSession.value || isStreaming.value) return


  inputMessage.value = t('ui.researchKeywordPrompt', { keyword })
  nextTick(() => {
    sendMessage()
  })
}


function handleSendEnter() {
  if (isComposing.value) return
  sendMessage()
}

function isPreCompactMessage(index: number): boolean {
  const dividerIndex = messages.value.findIndex(m => m.role === 'compact_divider')
  if (dividerIndex === -1) return false
  return index < dividerIndex
}


async function sendMessage() {
  const question = inputMessage.value.trim()
  if (!question || !currentSession.value || isStreaming.value) return
  const needsTitle = shouldGenerateTitleForCurrentTurn()

  inputMessage.value = ''
  resetTextareaHeight()
  isUserScrolling.value = false
  showScrollToBottom.value = false

  if (needsTitle) {
    void generateTitleForSession(currentSession.value.id, question, getSelectedSessionTitleFileNames())
  }
  ask(question)
}


const copyToastVisible = ref(false)
const copyToastMessage = ref('')
let copyToastTimer: ReturnType<typeof setTimeout> | null = null

function showCopyToast(message: string) {
  copyToastMessage.value = message
  copyToastVisible.value = true
  if (copyToastTimer) clearTimeout(copyToastTimer)
  copyToastTimer = setTimeout(() => {
    copyToastVisible.value = false
  }, 2000)
}


async function copyMessageAsText(msg: Message) {
  const markdown = getMessageTextContent(msg)

  let plainText = markdown

    .replace(/^#{1,6}\s+/gm, '')

    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/\*(.+?)\*/g, '$1')
    .replace(/__(.+?)__/g, '$1')
    .replace(/_(.+?)_/g, '$1')

    .replace(/`([^`]+)`/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1')
    .replace(/^[\s]*[-*+]\s+/gm, '')
    .replace(/^[\s]*\d+\.\s+/gm, '')
    .replace(/^>\s*/gm, '')
    .replace(/```[\s\S]*?```/g, (match) => {
      return match.replace(/```\w*\n?/g, '').replace(/```$/g, '')
    })
    .replace(/\n{3,}/g, '\n\n')
    .trim()

  try {
    await copyTextToClipboard(plainText)
    showCopyToast(t('ui.copiedAsPlainText'))
  } catch (err) {
    console.error('Copy failed:', err)
    showCopyToast(t('ui.copyFailed'))
  }
}

/** A mind-map topic was chosen: ask about it in the current chat. */
function handleAskInChat({ topic, context }: { topic: string; context: string }) {
  // A mind-map topic is a question about the sources; it makes no sense as a general chat.
  if (isGeneralChat.value) {
    showToast(t('ui.mindMapNeedsSources'), 'warning', 4000)
    return
  }
  if (isStreaming.value) {
    showToast(t('ui.chatBusyTryLater'), 'warning')
    return
  }
  inputMessage.value = context && context !== topic
    ? t('ui.mindMapAskPromptWithContext', { topic, context })
    : t('ui.mindMapAskPrompt', { topic })
  activePanel.value = 'chat'
  void sendMessage()
}

async function handleSaveMessageAsNote(msg: Message) {
  await saveMessageAsNote(msg)
  // Notes live in the quick-tools results list; bring it into view.
  showQuickToolResults()
}

async function confirmRegenerateFeature() {
  const confirmed = await showConfirm({
    title: t('ui.regenerateConfirmTitle'),
    message: t('ui.regenerateConfirmMessage'),
    type: 'warning',
    confirmText: t('ui.regenerate'),
    cancelText: t('ui.cancel'),
  })
  if (confirmed) await regenerateActiveFeature()
}

async function copyMessageAsMarkdown(msg: Message) {
  const markdown = getMessageTextContent(msg)

  try {
    await copyTextToClipboard(markdown)
    showCopyToast(t('ui.copiedAsMarkdown'))
  } catch (err) {
    console.error('Copy failed:', err)
    showCopyToast(t('ui.copyFailed'))
  }
}

async function copyUserMessage(msg: Message) {
  try {
    await copyTextToClipboard(msg.content || '')
    showCopyToast(t('ui.copied2'))
  } catch (err) {
    console.error('Copy failed:', err)
    showCopyToast(t('ui.copyFailed'))
  }
}

function startEditMessage(msg: Message) {
  if (isStreaming.value) return

  editingMessageId.value = msg.id
  editingContent.value = msg.content || ''
  nextTick(() => {
    autoResizeEditTextarea()
    editTextareaRef.value[0]?.focus()
  })
}

function autoResizeEditTextarea() {
  const textarea = editTextareaRef.value[0]
  if (!textarea) return

  const minHeight = 60
  const maxHeight = 300

  textarea.style.overflowY = 'hidden'
  textarea.style.height = minHeight + 'px'

  const scrollHeight = textarea.scrollHeight
  const newHeight = Math.max(minHeight, Math.min(scrollHeight, maxHeight))

  textarea.style.height = newHeight + 'px'

  if (scrollHeight > maxHeight) {
    textarea.style.overflowY = 'auto'
  }
}

function cancelEditMessage() {
  editingMessageId.value = null
  editingContent.value = ''
}

function submitEditMessage(msg: Message) {
  const content = editingContent.value.trim()
  if (!content || isStreaming.value) return
  cancelEditMessage()
  askAgain(msg, content)
  scrollToBottom()
}

function isLastAssistantMessage(index: number): boolean {
  for (let i = index + 1; i < messages.value.length; i++) {
    if (messages.value[i]?.role === 'assistant') {
      return false
    }
  }
  return messages.value[index]?.role === 'assistant'
}

function shouldShowMessageActions(index: number): boolean {
  const msg = messages.value[index]
  if (!msg || msg.role !== 'assistant') return false

  if (index === messages.value.length - 1) return true

  const nextMsg = messages.value[index + 1]
  if (nextMsg?.role === 'user') return true

  return false
}

function regenerateMessage(assistantIndex: number) {
  const question = messages.value.slice(0, assistantIndex).reverse().find(message => message.role === 'user')
  if (!question || isStreaming.value) return
  askAgain(question, question.content || '')
  scrollToBottom()
}


function goBack() {
  router.push('/')
}

function calculateTitleWidth(text: string): string {
  let width = 0
  for (const char of text) {
    if (/[\u4e00-\u9fa5]/.test(char)) {
      width += 16
    } else {
      width += 10
    }
  }
  width += 32
  return Math.max(150, Math.min(width, 600)) + 'px'
}

function updateTitleInputWidth() {
  titleInputWidth.value = calculateTitleWidth(editingTitleValue.value)
}

function startTitleEdit() {
  if (!project.value) return
  editingTitleValue.value = project.value.name
  titleInputWidth.value = calculateTitleWidth(project.value.name)
  isEditingTitle.value = true
  nextTick(() => {
    titleInputRef.value?.focus()
    titleInputRef.value?.select()
  })
}

function cancelTitleEdit() {
  isEditingTitle.value = false
  editingTitleValue.value = ''
}

function handleTitleEnter() {
  if (isTitleComposing.value) return
  titleInputRef.value?.blur()
}

async function handleTitleBlur() {
  if (!project.value) {
    cancelTitleEdit()
    return
  }

  const newName = editingTitleValue.value.trim()
  const oldName = project.value.name

  if (!newName || newName === oldName) {
    cancelTitleEdit()
    return
  }

  try {
    const updated = await updateProject(project.value.id, { name: newName })
    project.value = { ...project.value, ...updated }
  } catch (error) {
    console.error('Failed to rename project:', error)
    showToast(requestErrorMessage(error, t('ui.renameFailed')), 'error', 5000)
  }

  isEditingTitle.value = false
  editingTitleValue.value = ''
}

function openRenameModal(type: 'file' | 'feature' | 'workflow', id: string, name: string) {
  openMenuFileId.value = null
  renameModal.visible = true
  renameModal.type = type
  renameModal.id = id
  renameModal.name = name
  renameModal.saving = false
}

function closeRenameModal() {
  renameModal.visible = false
}

async function handleRenameConfirm(rawName: string) {
  const newName = rawName.trim()
  if (!newName || newName === renameModal.name) {
    closeRenameModal()
    return
  }

  renameModal.saving = true

  try {
    if (renameModal.type === 'file') {
      await renameFile(renameModal.id, newName)
    } else if (renameModal.type === 'workflow') {
      await renameWorkflowTitle(renameModal.id, newName)
    } else {
      await renameFeatureTitle(renameModal.id, newName)
    }
    closeRenameModal()
    showToast(t('ui.renameSuccess'), 'success')
  } catch (error) {
    console.error('Failed to rename:', error)
    renameModal.saving = false
    showToast(t('ui.renameFailed'), 'error')
  }
}


async function handleCreateNewSession() {
  try {
    showSession(await createSession(projectId))
    sessions.value = (await getSessions(projectId)).sessions
  } catch (error) {
    console.error('Failed to create new session:', error)
    showToast(requestErrorMessage(error, t('ui.operationFailed')), 'error', 5000)
  }
}

async function handleSwitchSession(sessionId: string) {
  if (sessionId === currentSession.value?.id) {
    showSessionHistory.value = false
    return
  }

  isExportSelectionMode.value = false
  selectedUserMessageIds.value = []

  try {
    showSession(await loadChatSession(sessionId, MESSAGES_PAGE_SIZE))
    showSessionHistory.value = false
    nextTick(() => forceScrollToBottom())
  } catch (error) {
    console.error('Failed to switch session:', error)
    showToast(requestErrorMessage(error, t('ui.chatLoadFailed')), 'error', 5000)
  }
}

async function handleDeleteSession(sessionId: string, title: string) {
  const displayTitle = displaySessionTitleText(title)
  const confirmed = await showConfirm({
    title: t('ui.deleteChat'),
    message: t('ui.deleteChatMessage', { title: displayTitle }),
    type: 'danger',
    confirmText: t('ui.delete'),
    cancelText: t('ui.cancel')
  })
  if (!confirmed) return

  try {
    discardAnswer(sessionId)
    await deleteSession(sessionId)
    sessions.value = sessions.value.filter(s => s.id !== sessionId)

    if (currentSession.value?.id === sessionId) {
      if (sessions.value.length > 0) {
        await handleSwitchSession(sessions.value[0]!.id)
      } else {
        await handleCreateNewSession()
      }
    }
  } catch (error) {
    console.error('Failed to delete session:', error)
    showToast(requestErrorMessage(error, t('ui.operationFailed')), 'error', 5000)
  }
}

function startSessionTitleEdit() {
  if (!currentSession.value) return
  editingSessionTitleValue.value = currentSession.value.title || ''
  isEditingSessionTitle.value = true
}

function cancelSessionTitleEdit() {
  isEditingSessionTitle.value = false
  editingSessionTitleValue.value = ''
}

async function saveSessionTitle() {
  if (!currentSession.value) {
    isEditingSessionTitle.value = false
    return
  }

  const newTitle = editingSessionTitleValue.value.trim()
  if (!newTitle || newTitle === currentSession.value.title) {
    isEditingSessionTitle.value = false
    return
  }

  try {
    const updated = await updateSessionTitle(currentSession.value.id, newTitle)
    currentSession.value.title = updated.title
    const idx = sessions.value.findIndex(s => s.id === currentSession.value!.id)
    if (idx !== -1 && sessions.value[idx]) {
      sessions.value[idx]!.title = updated.title
    }
  } catch (error) {
    console.error('Failed to update session title:', error)
    showToast(requestErrorMessage(error, t('ui.renameFailed')), 'error', 5000)
  } finally {
    isEditingSessionTitle.value = false
  }
}

async function handleWorkflowCitationClick(part: FeatureCitationRefPart, feature: WorkflowContentFeature) {
  activeChatCitationNum.value = null
  activeFeatureCitationNum.value = null
  activeWorkflowCitationNum.value = part.display_num
  activeWorkflowFeatureId.value = feature.id

  const citationMeta = feature.citations?.[part.citation_id]
  const citationType = citationMeta?.type

  if (citationType === 'image' || citationType === 'pdf_image') {
    const fileId = citationMeta?.file_id

    if (fileId) {
      await openImageCitationSource({
        fileId,
        fileName: citationMeta?.file_name || '',
        imageName: citationMeta?.image_name,
        imageIndex: citationMeta?.image_index,
        page: citationMeta?.page
      })
    }
    return
  }

  const segmentId = part.segment_id || citationMeta?.segment_id
  if (!segmentId) {
    console.warn('Citation segment_id not found:', part)
    return
  }

  const fileIdFromSegment = segmentId.split('_s_')[0]!

  const file = files.value.find(f => f.id === fileIdFromSegment)

  if (file) {
    const workflowPanel = document.querySelector('.workflow-detail-panel')
    const citationEl = workflowPanel?.querySelector(
      `.inline-citation.active[data-display-num="${part.display_num}"]`
    ) as HTMLElement | null

    const beforeRect = citationEl?.getBoundingClientRect()

    await openFilePreview(fileIdFromSegment, segmentId)

    await new Promise(resolve => setTimeout(resolve, 250))

    const afterRect = citationEl?.getBoundingClientRect()

    if (beforeRect && afterRect) {
      const deltaY = afterRect.top - beforeRect.top
      if (Math.abs(deltaY) > 50) {
        const contentEl = workflowPanel?.querySelector('.workflow-report-content')
        contentEl?.scrollBy({ top: deltaY, behavior: 'smooth' })
      }
    }
  }
}

// Ticks every minute so relative times ("5 minutes ago") stay current while the page is open.
const relativeTimeNow = ref(Date.now())
const relativeTimeTimer = window.setInterval(() => { relativeTimeNow.value = Date.now() }, 60_000)
onUnmounted(() => window.clearInterval(relativeTimeTimer))

function formatTime(isoString: string): string {
  void relativeTimeNow.value
  return formatRelativeTime(isoString)
}

function formatMessageTime(isoString: string): string {
  return formatMessageTimestamp(isoString)
}

defineExpose({ titleInputRef })
</script>

<style scoped>
.project-page {
  height: 100vh;
  height: 100dvh; /* without the address bar of phone browsers */
  display: flex;
  flex-direction: column;
  background: var(--bg-page);
  overflow: hidden;
}

.project-page.resizing {
  cursor: col-resize;
  user-select: none;
}


.project-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  height: 56px;
  padding: 0 16px;
  background: var(--bg-page);
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.back-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  padding: 4px;
  border-radius: var(--radius-md);
  cursor: pointer;
}

.back-btn:hover {
  background: var(--bg-hover);
}


.project-title-wrapper {
  display: flex;
  align-items: center;
  min-width: 0;
}

.project-title {
  max-width: min(52vw, 640px);
  font-size: 20px;
  font-weight: 400;
  color: var(--text-primary);
  cursor: text;
  padding: 4px 10px;
  margin: -4px -8px;
  border-radius: var(--radius-sm);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  transition: background 0.15s;
}

.project-title:hover {
  background: var(--bg-hover);
}

.project-title-input {
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 400;
  color: var(--text-primary);
  background: var(--bg-white);
  border: 1px solid var(--primary-color);
  border-radius: var(--radius-sm);
  padding: 3px 9px;
  margin: -4px -8px;
  outline: none;
  box-shadow: var(--focus-ring);
  transition: width 0.1s ease;
}






.project-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 0 12px;
}


.project-body {
  flex: 1;
  display: flex;
  overflow: hidden;
  gap: 0;
}


.panel-tabs {
  display: flex;
  gap: 4px;
  margin-bottom: 8px;
  padding: 4px;
  background: var(--bg-tertiary);
  border-radius: var(--radius-full);
}

.panel-tab {
  flex: 1;
  padding: 8px 12px;
  border-radius: var(--radius-full);
  background: transparent;
  color: var(--text-secondary);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
}

.panel-tab[aria-selected='true'] {
  background: var(--bg-white);
  color: var(--text-primary);
  box-shadow: var(--shadow-sm);
}

.narrow .project-main {
  padding: 0 8px;
}

.narrow .project-title {
  margin-left: 0;
}

.narrow :deep(.sources-panel),
.narrow :deep(.chat-panel),
.narrow :deep(.studio-panel) {
  display: none;
  flex: 1 1 auto;
  width: 100% !important;
  min-width: 0 !important;
  max-width: none !important;
}

.narrow.shows-sources :deep(.sources-panel),
.narrow.shows-chat :deep(.chat-panel),
.narrow.shows-studio :deep(.studio-panel) {
  display: flex;
}

.narrow .project-footer {
  padding: 4px 2px 6px;
  font-size: 11px;
}

.project-footer {
  text-align: center;
  padding: 6px 2px 8px;
  font-size: 12px;
  color: var(--text-tertiary);
}


.panel-header {
  padding: 16px 20px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  overflow: visible;
  position: relative;
  z-index: 10;
}

.panel-title {
  font-size: 16px;
  font-weight: 500;
  color: var(--text-primary);
}

.panel-toggle-btn {
  width: 24px;
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border-radius: 6px;
  color: var(--text-tertiary);
  transition: background 0.15s, color 0.15s;
}

.panel-toggle-btn:hover {
  background: var(--bg-hover);
  color: var(--text-secondary);
}


.resizer {
  width: 12px;
  cursor: col-resize;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  flex-shrink: 0;
}

.resizer:hover {
  background: transparent;
}

.resizer.hidden {
  display: none;
}

.resizer-line {
  width: 4px;
  height: 32px;
  background: transparent;
  border-radius: 2px;
  transition: background 0.15s, height 0.2s var(--ease-emphasized);
}

.resizer:hover .resizer-line,
.project-page.resizing .resizer-line {
  background: var(--border-strong);
  height: 56px;
}


.collapsed-sidebar {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 12px 6px;
  background: var(--bg-white);
  border-radius: 16px;
  flex-shrink: 0;
}

.collapsed-sidebar.left {

}

.collapsed-sidebar.right {

}

.collapsed-icon-btn {
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border-radius: 10px;
  color: var(--text-secondary);
  cursor: pointer;
  transition: background 0.15s, color 0.15s;
  position: relative;
}

.collapsed-icon-btn:hover:not(.disabled) {
  background: var(--bg-hover);
  color: var(--primary-color);
}

.collapsed-icon-btn.disabled {
  color: var(--text-tertiary);
  opacity: 0.6;
  cursor: not-allowed;
}

.icon-badge {
  position: absolute;
  top: 2px;
  right: 2px;
  min-width: 16px;
  height: 16px;
  padding: 0 4px;
  background: var(--primary-fill);
  color: white;
  border-radius: 8px;
  font-size: 10px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: center;
}

.agent-role-toggle {
  display: inline-flex;
  align-items: center;
  background: var(--bg-main);
  border-radius: 14px;
  padding: 2px;
  gap: 2px;
}

.agent-role-toggle .role-btn {
  position: relative;
  padding: 4px 10px;
  font-size: 12px;
  color: var(--text-tertiary);
  background: transparent;
  border-radius: 12px;
  transition: all 0.2s;
  cursor: pointer;
  white-space: nowrap;
}

.agent-role-toggle .role-btn:hover {
  color: var(--text-secondary);
}

.agent-role-toggle .role-btn.active {
  background: var(--bg-white);
  color: var(--primary-color);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
}


.agent-role-toggle .role-tooltip {
  position: absolute;
  bottom: calc(100% + 8px);
  left: 50%;
  transform: translateX(-50%);
  padding: 6px 10px;
  background: var(--bg-inverse);
  color: white;
  font-size: 12px;
  border-radius: 6px;
  white-space: nowrap;
  opacity: 0;
  visibility: hidden;
  transition: opacity 0.2s, visibility 0.2s;
  pointer-events: none;
  z-index: 100;
}

.agent-role-toggle .role-tooltip::after {
  content: '';
  position: absolute;
  top: 100%;
  left: 50%;
  transform: translateX(-50%);
  border: 5px solid transparent;
  border-top-color: var(--text-primary);
}

.agent-role-toggle .role-btn:hover .role-tooltip {
  opacity: 1;
  visibility: visible;
}

</style>
