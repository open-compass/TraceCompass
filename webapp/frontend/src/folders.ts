import { isTrajectoryFile, type UploadFile } from './api'
import { fileReadError } from './fileErrors'

interface Entry {
  name: string
  isDirectory: boolean
  isFile: boolean
  file?: (success: (file: File) => void, error: (error: DOMException) => void) => void
  createReader?: () => {
    readEntries: (success: (entries: Entry[]) => void, error: (error: DOMException) => void) => void
  }
}

export function folderFromSelection(files: FileList | null): { name: string; files: UploadFile[] } | null {
  if (!files?.length) return null
  const selected = Array.from(files)
  const firstPath = selected[0].webkitRelativePath
  if (!firstPath?.includes('/')) throw new Error('请选择一个文件夹。')
  const name = firstPath.split('/')[0]
  if (selected.some(file => !file.webkitRelativePath.startsWith(`${name}/`))) {
    throw new Error('请一次选择一个文件夹。')
  }
  return { name, files: selected.map(file => ({ file, path: file.webkitRelativePath })) }
}

// readEntries can return a directory in multiple batches (commonly 100 entries).
async function readDirectory(entry: Entry, path: string, output: UploadFile[]): Promise<void> {
  try {
    if (entry.isFile && entry.file) {
      if (!isTrajectoryFile(path)) return
      const file = await new Promise<File>((resolve, reject) => entry.file!(resolve, reject))
      output.push({ file, path })
      return
    }
    if (!entry.isDirectory || !entry.createReader) return
    const reader = entry.createReader()
    while (true) {
      const children = await new Promise<Entry[]>((resolve, reject) => reader.readEntries(resolve, reject))
      if (!children.length) break
      for (const child of children) await readDirectory(child, `${path}/${child.name}`, output)
    }
  } catch (error) {
    throw fileReadError(path, error)
  }
}

export async function folderFromDrop(transfer: DataTransfer): Promise<{ name: string; files: UploadFile[] }> {
  const items = Array.from(transfer.items).filter(item => item.kind === 'file')
  const item = items[0] as (DataTransferItem & { webkitGetAsEntry?: () => Entry | null }) | undefined
  let entry: Entry | null | undefined
  try { entry = items.length === 1 ? item?.webkitGetAsEntry?.() : null }
  catch (error) { throw fileReadError('文件夹', error) }
  if (!entry?.isDirectory) throw new Error('请拖入一个文件夹。')
  const files: UploadFile[] = []
  await readDirectory(entry, entry.name, files)
  if (!files.length) throw new Error('文件夹中没有可分析的轨迹文件。')
  return { name: entry.name, files }
}
