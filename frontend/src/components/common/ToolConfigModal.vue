<template>
  <Teleport to="body">
    <div v-if="visible" class="tool-config-overlay" @click.self="handleClose">
      <div class="tool-config-modal">
        <div class="tool-config-header">
          <h3>{{ modalHeading }}</h3>
          <button class="tool-config-close" @click="handleClose" :aria-label="t('ui.close')">
            <svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor">
              <path d="M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z"/>
            </svg>
          </button>
        </div>
        <div class="tool-config-content">
          
          <div class="tool-config-files">
            <div class="files-header" @click="toggleSelectAll">
              <span class="files-title">{{ t('ui.selectFiles') }}</span>
              <div class="files-header-right">
                <span class="files-count">{{ localSelectedIds.length }}/{{ selectableFiles.length }}</span>
                <div class="select-all-checkbox" :class="{ checked: isAllSelected, indeterminate: isPartialSelected }">
                  <svg v-if="isAllSelected" viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
                    <path d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                  </svg>
                  <svg v-else-if="isPartialSelected" viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
                    <path d="M19 13H5v-2h14v2z"/>
                  </svg>
                </div>
              </div>
            </div>
            <div class="files-list">
              <div
                v-for="file in selectableFiles"
                :key="file.id"
                class="file-item"
                :class="{ selected: localSelectedIds.includes(file.id) }"
                @click="toggleFileSelection(file.id)"
              >
                <div class="file-icon" :class="getFileIconClass(file.file_type)">
                  
                  <svg v-if="isAudioType(file.file_type)" viewBox="0 0 24 24" width="16" height="16" fill="currentColor">
                    <path d="M12 3v10.55c-.59-.34-1.27-.55-2-.55-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4V7h4V3h-6z"/>
                  </svg>
                  
                  <svg v-else viewBox="0 0 24 24" width="16" height="16" fill="currentColor">
                    <path d="M14 2H6c-1.1 0-1.99.9-1.99 2L4 20c0 1.1.89 2 1.99 2H18c1.1 0 2-.9 2-2V8l-6-6zm2 16H8v-2h8v2zm0-4H8v-2h8v2zm-3-5V3.5L18.5 9H13z"/>
                  </svg>
                </div>
                <span class="file-name">{{ file.file_name }}</span>
                <div class="file-checkbox" :class="{ checked: localSelectedIds.includes(file.id) }">
                  <svg v-if="localSelectedIds.includes(file.id)" viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
                    <path d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                  </svg>
                </div>
              </div>
              <div v-if="selectableFiles.length === 0" class="files-empty">
                {{ t('ui.noSelectableFiles') }}
              </div>
            </div>
          </div>

          
          <div class="tool-config-body">
            <div class="tool-info" :class="{ compact: isCustomTool }">
              <div class="tool-info-icon" :class="toolIconClass">
                <svg v-bind="getToolIconSvgProps(toolIconName, 24)">
                  <path v-for="(d, idx) in toolIconDef.paths" :key="idx" :d="d" />
                </svg>
              </div>
              <div class="tool-info-copy">
                <p class="tool-info-title">{{ toolDescription }}</p>
                <p class="tool-info-hint">{{ toolHint }}</p>
              </div>
            </div>

            <div class="tool-title-input">
              <label class="tool-config-label">{{ t('ui.quickToolNameOptional') }}</label>
              <input
                v-model="titleText"
                class="tool-config-input"
                :placeholder="t('ui.leaveBlankAndAiWillNameItFrom')"
                maxlength="100"
              />
            </div>

            <div v-if="hasBuiltinPrompt" class="tool-preset-prompt">
              <label class="tool-config-label">{{ t('ui.builtInPrompt') }}</label>
              <textarea
                class="tool-config-textarea preset-prompt-input"
                :value="builtinPrompt"
                rows="5"
                readonly
              ></textarea>
            </div>

            <template v-if="!hidePrompt">
              <div class="tool-prompt">
                <label class="tool-config-label">
                  {{ promptLabel }}
                  <span v-if="!hasBuiltinPrompt" class="required">*</span>
                </label>
                <textarea
                  v-model="promptText"
                  class="tool-config-textarea prompt-input"
                  rows="4"
                  :placeholder="promptPlaceholderText"
                ></textarea>
              </div>
            </template>
            <p v-else class="tool-config-hint developing">
              <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor">
                <path d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm1 15h-2v-6h2v6zm0-8h-2V7h2v2z"/>
              </svg>
              {{ t('ui.customRequirementsComingSoonUseDefault') }}
            </p>
          </div>
        </div>
        <div class="tool-config-footer">
          <button class="tool-config-btn cancel" @click="handleClose">{{ t('ui.cancel') }}</button>
          <button class="tool-config-btn confirm" :disabled="!canConfirm" @click="handleConfirm">{{ t('ui.generate') }}</button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { useEscapeClose } from '../../composables/useEscapeClose'
import { ref, watch, computed } from 'vue'
import { t } from '../../i18n'
import { TOOL_TYPES, getToolIconDefinition, getToolIconSvgProps } from '../../views/projectPage/toolTypes'

interface FileItem {
  id: string
  file_name: string
  file_type: string
  status: string
}

const props = defineProps<{
  visible: boolean
  toolType: string
  toolTitle: string
  description?: string
  hint?: string
  builtinPrompt?: string
  promptPlaceholder?: string
  hidePrompt?: boolean
  files?: FileItem[]
  selectedFileIds?: string[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'confirm', toolType: string, title: string, prompt: string, fileIds: string[]): void
}>()

const promptText = ref('')
const titleText = ref('')
const localSelectedIds = ref<string[]>([])

const isCustomTool = computed(() => props.toolType === 'custom_feature')
const toolIconName = computed(() => TOOL_TYPES.find(item => item.type === props.toolType)?.icon || (isCustomTool.value ? 'custom' : 'positioning'))
const toolIconDef = computed(() => getToolIconDefinition(toolIconName.value))
const toolIconClass = computed(() => `tool-${(props.toolType || 'custom').replace(/_/g, '-')}`)
const modalHeading = computed(() => props.toolTitle || t('ui.customQuickTool'))
const builtinPrompt = computed(() => (props.builtinPrompt || '').trim())
const hasBuiltinPrompt = computed(() => !props.hidePrompt && builtinPrompt.value.length > 0)
const toolDescription = computed(() => props.description || props.toolTitle || t('ui.customQuickToolConfigHint'))
const toolHint = computed(() => {
  if (props.hint) return props.hint
  return isCustomTool.value ? t('ui.customQuickToolPromptHint') : t('ui.quickToolConfigHint')
})
const promptLabel = computed(() => hasBuiltinPrompt.value ? t('ui.additionalRequirementsOptional') : t('ui.quickToolInstructions'))
const promptPlaceholderText = computed(() => {
  if (props.promptPlaceholder) return props.promptPlaceholder
  return hasBuiltinPrompt.value
    ? t('ui.optionallyAddOutputStyleFocusAreasLengthRequirements')
    : t('ui.customQuickToolPromptPlaceholder')
})
const canConfirm = computed(() => {
  if (localSelectedIds.value.length === 0) return false
  if (props.hidePrompt) return true
  return hasBuiltinPrompt.value || promptText.value.trim().length > 0
})


const AUDIO_TYPES = ['wav', 'mp3', 'm4a']

const IMAGE_TYPES = ['jpg', 'jpeg', 'png', 'webp']


const selectableFiles = computed(() => {
  if (!props.files) return []
  return props.files.filter(f =>
    f.status === 'ready' && !IMAGE_TYPES.includes(f.file_type?.toLowerCase() || '')
  )
})


function isAudioType(fileType: string): boolean {
  return AUDIO_TYPES.includes(fileType?.toLowerCase() || '')
}


function getFileIconClass(fileType: string): string {
  if (isAudioType(fileType)) return 'audio'
  return 'document'
}


function toggleFileSelection(fileId: string) {
  const index = localSelectedIds.value.indexOf(fileId)
  if (index === -1) {
    localSelectedIds.value.push(fileId)
  } else {
    localSelectedIds.value.splice(index, 1)
  }
}


const isAllSelected = computed(() => {
  return selectableFiles.value.length > 0 && localSelectedIds.value.length === selectableFiles.value.length
})


const isPartialSelected = computed(() => {
  return localSelectedIds.value.length > 0 && localSelectedIds.value.length < selectableFiles.value.length
})


function toggleSelectAll() {
  if (isAllSelected.value) {
    localSelectedIds.value = []
  } else {
    localSelectedIds.value = selectableFiles.value.map(f => f.id)
  }
}


watch(() => props.visible, (newVal) => {
  if (newVal) {
    
    
    const selectableIds = new Set(selectableFiles.value.map(f => f.id))
    localSelectedIds.value = (props.selectedFileIds || []).filter(id => selectableIds.has(id))
    promptText.value = ''
    titleText.value = ''
  } else {
    promptText.value = ''
    titleText.value = ''
    localSelectedIds.value = []
  }
})

function handleClose() {
  emit('close')
}

function handleConfirm() {
  if (!canConfirm.value) return
  emit('confirm', props.toolType, titleText.value.trim(), promptText.value.trim(), localSelectedIds.value)
}

useEscapeClose(() => props.visible, () => handleClose())
</script>

<style scoped>
.tool-config-overlay {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  bottom: 0;
  background: rgba(0, 0, 0, 0.5);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 2000;
  animation: fadeIn 0.2s ease;
}

@keyframes fadeIn {
  from { opacity: 0; }
  to { opacity: 1; }
}

.tool-config-modal {
  width: 920px;
  max-width: 95vw;
  height: 700px;
  max-height: 95vh;
  background: var(--bg-white);
  border-radius: var(--radius-xl);
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.2);
  animation: slideUp 0.25s ease;
  display: flex;
  flex-direction: column;
}

@keyframes slideUp {
  from {
    opacity: 0;
    transform: translateY(20px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.tool-config-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 24px 16px;
  border-bottom: 1px solid var(--border-light);
  flex-shrink: 0;
}

.tool-config-header h3 {
  font-size: 18px;
  font-weight: 600;
  color: var(--text-primary);
  margin: 0;
}

.tool-config-close {
  width: 32px;
  height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  background: transparent;
  border: none;
  border-radius: 50%;
  color: var(--text-tertiary);
  cursor: pointer;
  transition: all 0.15s;
}

.tool-config-close:hover {
  background: var(--bg-hover);
  color: var(--text-secondary);
}

.tool-config-content {
  display: flex;
  flex: 1;
  min-height: 0;
  overflow: hidden;
}


.tool-config-files {
  width: 280px;
  border-right: 1px solid var(--border-light);
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
}

.files-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  cursor: pointer;
}

.files-header:hover .select-all-checkbox {
  border-color: var(--primary-color);
}

.files-header-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.select-all-checkbox {
  width: 16px;
  height: 16px;
  border: 1.5px solid var(--border-color);
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: all 0.15s;
}

.select-all-checkbox.checked {
  background: var(--primary-fill);
  border-color: var(--primary-color);
  color: white;
}

.select-all-checkbox.indeterminate {
  background: var(--primary-fill);
  border-color: var(--primary-color);
  color: white;
}

.files-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
}

.files-count {
  font-size: 12px;
  color: var(--text-tertiary);
}

.files-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px;
}

.file-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.15s;
}

.file-item:hover {
  background: var(--bg-hover);
}

.file-checkbox {
  width: 16px;
  height: 16px;
  border: 1.5px solid var(--border-color);
  border-radius: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: all 0.15s;
}

.file-checkbox.checked {
  background: var(--primary-fill);
  border-color: var(--primary-color);
  color: white;
}

.file-icon {
  width: 20px;
  height: 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  color: var(--text-tertiary);
}

.file-icon.audio {
  color: light-dark(#9333ea, #ccabfd);
}

.file-icon.document {
  color: var(--primary-color);
}

.file-name {
  flex: 1;
  font-size: 13px;
  color: var(--text-primary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.files-empty {
  padding: 20px;
  text-align: center;
  color: var(--text-tertiary);
  font-size: 13px;
}


.tool-config-body {
  flex: 1;
  padding: 20px 24px;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
  gap: 12px;
}

.tool-info {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  flex-shrink: 0;
}

.tool-info-icon {
  width: 56px;
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 12px;
  background: linear-gradient(135deg, light-dark(rgba(199, 210, 254, 0.5), rgba(39, 46, 82, 0.5)) 0%, rgba(165, 180, 252, 0.5) 100%);
  color: light-dark(#4f46e5, #adb8fe);
  flex-shrink: 0;
}

.tool-info-icon.tool-objective-positioning {
  background: linear-gradient(135deg, light-dark(rgba(165, 243, 252, 0.55), rgba(0, 54, 59, 0.55)) 0%, light-dark(rgba(103, 232, 249, 0.48), rgba(0, 58, 65, 0.48)) 100%);
  color: light-dark(#0e7490, #75cbea);
}

.tool-info-icon.tool-audience-profile {
  background: linear-gradient(135deg, light-dark(rgba(254, 240, 138, 0.55), rgba(51, 44, 0, 0.55)) 0%, light-dark(rgba(253, 186, 116, 0.42), rgba(76, 44, 2, 0.42)) 100%);
  color: light-dark(#b45309, #fea574);
}

.tool-info-icon.tool-comparative-analysis {
  background: linear-gradient(135deg, light-dark(rgba(199, 210, 254, 0.55), rgba(39, 46, 82, 0.55)) 0%, rgba(165, 180, 252, 0.48) 100%);
  color: light-dark(#4338ca, #adb8fe);
}

.tool-info-icon.tool-content-summary {
  background: linear-gradient(135deg, light-dark(rgba(187, 247, 208, 0.58), rgba(3, 55, 30, 0.58)) 0%, light-dark(rgba(134, 239, 172, 0.5), rgba(11, 60, 33, 0.5)) 100%);
  color: light-dark(#15803d, #7cd591);
}

.tool-info-icon.tool-timeline {
  background: linear-gradient(135deg, light-dark(rgba(153, 246, 228, 0.55), rgba(0, 56, 48, 0.55)) 0%, light-dark(rgba(94, 234, 212, 0.48), rgba(0, 60, 52, 0.48)) 100%);
  color: light-dark(#0f766e, #79d0c6);
}

.tool-info-icon.tool-mind-map {
  background: linear-gradient(135deg, light-dark(rgba(233, 213, 255, 0.58), rgba(55, 38, 72, 0.58)) 0%, light-dark(rgba(216, 180, 254, 0.5), rgba(62, 42, 81, 0.5)) 100%);
  color: light-dark(#7e22ce, #ccabfd);
}

.tool-info-icon.tool-flashcards {
  background: linear-gradient(135deg, light-dark(rgba(254, 205, 211, 0.58), rgba(73, 34, 41, 0.58)) 0%, light-dark(rgba(253, 164, 175, 0.48), rgba(84, 37, 45, 0.48)) 100%);
  color: light-dark(#be123c, #fda0a4);
}

.tool-info-icon.tool-quiz {
  background: linear-gradient(135deg, light-dark(rgba(147, 197, 253, 0.55), rgba(24, 56, 89, 0.55)) 0%, rgba(96, 165, 250, 0.48) 100%);
  color: var(--primary-hover);
}

.tool-info-icon.tool-audio-overview {
  background: linear-gradient(135deg, light-dark(rgba(254, 215, 170, 0.6), rgba(69, 40, 0, 0.6)) 0%, rgba(251, 146, 60, 0.45) 100%);
  color: light-dark(#c2410c, #ffa385);
}

.tool-info-icon.tool-custom-feature {
  background:
    linear-gradient(135deg, rgba(20, 184, 166, 0.28) 0%, light-dark(rgba(250, 204, 21, 0.34), rgba(63, 48, 0, 0.34)) 100%),
    radial-gradient(circle at 85% 12%, light-dark(rgba(255, 255, 255, 0.68), rgba(30, 31, 36, 0.68)) 0%, light-dark(rgba(255, 255, 255, 0), rgba(30, 31, 36, 0)) 34%);
  border: 1px solid rgba(13, 148, 136, 0.28);
  color: light-dark(#0f766e, #79d0c6);
}

.tool-info-copy {
  min-width: 0;
}

.tool-info-title {
  margin: 0 0 6px 0;
  font-size: 15px;
  font-weight: 500;
  color: var(--text-primary);
}

.tool-info-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--text-secondary);
}

.tool-info.compact {
  gap: 12px;
}

.tool-info.compact .tool-info-icon {
  width: 48px;
  height: 48px;
}

.tool-title-input {
  margin-bottom: 4px;
  flex-shrink: 0;
}

.tool-config-label {
  display: block;
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
  margin: 0 0 12px 0;
  flex-shrink: 0;
}

.required {
  color: var(--error-color);
}

.tool-config-input {
  width: 100%;
  padding: 10px 12px;
  border: 1px solid var(--border-light);
  border-radius: 10px;
  font-size: 14px;
  height: 42px;
  color: var(--text-primary);
  background: var(--bg-white);
  outline: none;
  transition: all 0.2s;
}

.tool-config-input:focus {
  border-color: var(--primary-color);
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.12);
}

.tool-config-input::placeholder {
  color: var(--text-tertiary);
}

.tool-preset-prompt {
  display: flex;
  flex-direction: column;
  min-height: 150px;
  flex-shrink: 0;
}

.tool-prompt {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 140px;
}

.tool-config-textarea {
  width: 100%;
  min-height: 120px;
  padding: 12px 14px;
  border: 1px solid var(--border-light);
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.5;
  color: var(--text-primary);
  background: var(--bg-white);
  resize: none;
  outline: none;
  transition: all 0.2s;
}

.prompt-input {
  flex: 1;
}

.tool-config-textarea:focus {
  border-color: var(--primary-color);
  box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.12);
}

.preset-prompt-input {
  min-height: 150px;
  color: var(--text-secondary);
  background: var(--bg-main);
}

.tool-config-textarea::placeholder {
  color: var(--text-tertiary);
}

.tool-config-hint {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
  font-size: 12px;
  color: var(--text-tertiary);
  flex-shrink: 0;
}

.tool-config-hint svg {
  flex-shrink: 0;
}

.tool-config-hint.developing {
  padding: 16px;
  background: var(--bg-main);
  border-radius: 8px;
  margin: 0;
}

.tool-config-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 12px;
  padding: 16px 24px 20px;
  border-top: 1px solid var(--border-light);
  flex-shrink: 0;
}

.tool-config-btn {
  padding: 10px 24px;
  border-radius: var(--radius-full);
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s;
  border: none;
}

.tool-config-btn.cancel {
  background: var(--bg-main);
  color: var(--text-secondary);
  border: 1px solid var(--border-color);
}

.tool-config-btn.cancel:hover {
  background: var(--bg-hover);
  color: var(--text-primary);
}

.tool-config-btn.confirm {
  background: var(--primary-fill);
  color: white;
}

.tool-config-btn.confirm:hover:not(:disabled) {
  background: var(--primary-fill-hover);
}

.tool-config-btn.confirm:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
