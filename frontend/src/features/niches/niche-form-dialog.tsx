import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Textarea } from '@/components/ui/textarea'
import {
  createNiche,
  updateNiche,
  type Niche,
  type NicheInput,
} from '@/services/api'

const AVATAR_POSITIONS = ['inferior-direita', 'inferior-esquerda', 'superior-direita']
const LEGENDA_POSITIONS = ['inferior-esquerda', 'inferior-direita']

const EMPTY_INPUT: NicheInput = {
  display_name: '',
  tema: { topicos: [], hashtags: [], buscas: [] },
  tom_da_voz: '',
  cor_da_legenda: '#FFD400',
  avatar: {
    imagem: null,
    tamanho: 262,
    posicao: 'inferior-direita',
    borda_cor: '#FFD400',
    borda_largura: 6,
  },
  legenda: {
    fonte: 'Montserrat',
    tamanho: 44,
    cor_texto: '#FFFFFF',
    cor_fundo: '#000000',
    posicao: 'inferior-esquerda',
  },
}

function nicheToInput(niche: Niche): NicheInput {
  return {
    display_name: niche.display_name,
    tema: {
      topicos: [...niche.tema.topicos],
      hashtags: [...niche.tema.hashtags],
      buscas: [...niche.tema.buscas],
    },
    tom_da_voz: niche.tom_da_voz,
    cor_da_legenda: niche.cor_da_legenda,
    avatar: { ...niche.avatar },
    legenda: { ...niche.legenda },
  }
}

interface NicheFormDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  niche: Niche | null
  onSaved: () => void
}

export function NicheFormDialog({
  open,
  onOpenChange,
  niche,
  onSaved,
}: NicheFormDialogProps) {
  const editing = niche !== null
  // O formulário é remontado a cada abertura (key no pai), então o estado
  // inicial vem direto das props — sem sincronizar via useEffect.
  const [id, setId] = useState(niche?.id ?? '')
  const [input, setInput] = useState<NicheInput>(() =>
    niche ? nicheToInput(niche) : EMPTY_INPUT
  )
  const [saving, setSaving] = useState(false)

  const setTemaList = (key: 'topicos' | 'hashtags' | 'buscas', value: string) => {
    const list =
      key === 'buscas'
        ? value.split('\n').map((s) => s.trim()).filter(Boolean)
        : value.split(',').map((s) => s.trim()).filter(Boolean)
    setInput((prev) => ({ ...prev, tema: { ...prev.tema, [key]: list } }))
  }

  const handleSave = async () => {
    if (!editing && !id.trim()) {
      toast.error('Informe um id para o nicho (ex.: esportes).')
      return
    }
    if (!input.display_name.trim()) {
      toast.error('Informe o nome de exibição do nicho.')
      return
    }
    setSaving(true)
    try {
      if (editing) {
        await updateNiche(niche.id, input)
        toast.success(`Nicho ${niche.display_name} atualizado!`)
      } else {
        await createNiche({ ...input, id: id.trim() })
        toast.success(`Nicho ${input.display_name} criado!`)
      }
      onOpenChange(false)
      onSaved()
    } catch (err: unknown) {
      const message =
        err instanceof Error ? err.message : 'Não foi possível salvar o nicho.'
      toast.error('Falha ao salvar o nicho', { description: message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className='max-w-2xl border-border bg-card max-h-[90vh] overflow-y-auto'>
        <DialogHeader className='border-b border-border/60 pb-3'>
          <DialogTitle className='text-base font-bold text-foreground'>
            {editing ? `Editar nicho ${niche.display_name}` : 'Novo nicho'}
          </DialogTitle>
          <DialogDescription className='text-xs mt-0.5'>
            {editing
              ? 'As mudanças valem na hora — sem editar arquivo nem reiniciar a API.'
              : 'O nicho já pode disparar a esteira assim que for criado.'}
          </DialogDescription>
        </DialogHeader>

        <div className='grid gap-4 py-2 sm:grid-cols-2'>
          {!editing && (
            <div className='space-y-1.5'>
              <Label htmlFor='niche-id'>Id (slug)</Label>
              <Input
                id='niche-id'
                placeholder='esportes'
                value={id}
                onChange={(e) => setId(e.target.value)}
              />
            </div>
          )}
          <div className='space-y-1.5'>
            <Label htmlFor='niche-name'>Nome de exibição</Label>
            <Input
              id='niche-name'
              placeholder='Esportes'
              value={input.display_name}
              onChange={(e) =>
                setInput((prev) => ({ ...prev, display_name: e.target.value }))
              }
            />
          </div>
          <div className='space-y-1.5'>
            <Label htmlFor='niche-color'>Cor da legenda</Label>
            <div className='flex gap-2'>
              <Input
                id='niche-color'
                type='color'
                className='w-12 p-1'
                value={input.cor_da_legenda}
                onChange={(e) =>
                  setInput((prev) => ({ ...prev, cor_da_legenda: e.target.value }))
                }
              />
              <Input
                value={input.cor_da_legenda}
                onChange={(e) =>
                  setInput((prev) => ({ ...prev, cor_da_legenda: e.target.value }))
                }
              />
            </div>
          </div>
          <div className='space-y-1.5 sm:col-span-2'>
            <Label htmlFor='niche-topicos'>Tópicos (separados por vírgula)</Label>
            <Input
              id='niche-topicos'
              value={input.tema.topicos.join(', ')}
              onChange={(e) => setTemaList('topicos', e.target.value)}
            />
          </div>
          <div className='space-y-1.5 sm:col-span-2'>
            <Label htmlFor='niche-hashtags'>Hashtags (separadas por vírgula)</Label>
            <Input
              id='niche-hashtags'
              value={input.tema.hashtags.join(', ')}
              onChange={(e) => setTemaList('hashtags', e.target.value)}
            />
          </div>
          <div className='space-y-1.5 sm:col-span-2'>
            <Label htmlFor='niche-buscas'>Buscas da garimpagem (uma por linha)</Label>
            <Textarea
              id='niche-buscas'
              rows={3}
              value={input.tema.buscas.join('\n')}
              onChange={(e) => setTemaList('buscas', e.target.value)}
            />
          </div>
          <div className='space-y-1.5 sm:col-span-2'>
            <Label htmlFor='niche-tom'>Tom da voz</Label>
            <Textarea
              id='niche-tom'
              rows={2}
              value={input.tom_da_voz}
              onChange={(e) =>
                setInput((prev) => ({ ...prev, tom_da_voz: e.target.value }))
              }
            />
          </div>

          <div className='space-y-1.5'>
            <Label htmlFor='niche-avatar-size'>Avatar — tamanho (120–320px)</Label>
            <Input
              id='niche-avatar-size'
              type='number'
              min={120}
              max={320}
              value={input.avatar.tamanho}
              onChange={(e) =>
                setInput((prev) => ({
                  ...prev,
                  avatar: { ...prev.avatar, tamanho: Number(e.target.value) },
                }))
              }
            />
          </div>
          <div className='space-y-1.5'>
            <Label htmlFor='niche-avatar-pos'>Avatar — posição</Label>
            <Select
              value={input.avatar.posicao}
              onValueChange={(v) =>
                setInput((prev) => ({
                  ...prev,
                  avatar: { ...prev.avatar, posicao: v },
                }))
              }
            >
              <SelectTrigger id='niche-avatar-pos'>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {AVATAR_POSITIONS.map((p) => (
                  <SelectItem key={p} value={p}>
                    {p}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className='space-y-1.5'>
            <Label htmlFor='niche-avatar-border'>Avatar — cor da borda</Label>
            <div className='flex gap-2'>
              <Input
                id='niche-avatar-border'
                type='color'
                className='w-12 p-1'
                value={input.avatar.borda_cor}
                onChange={(e) =>
                  setInput((prev) => ({
                    ...prev,
                    avatar: { ...prev.avatar, borda_cor: e.target.value },
                  }))
                }
              />
              <Input
                value={input.avatar.borda_cor}
                onChange={(e) =>
                  setInput((prev) => ({
                    ...prev,
                    avatar: { ...prev.avatar, borda_cor: e.target.value },
                  }))
                }
              />
            </div>
          </div>
          <div className='space-y-1.5'>
            <Label htmlFor='niche-avatar-border-w'>Avatar — largura da borda (0–12px)</Label>
            <Input
              id='niche-avatar-border-w'
              type='number'
              min={0}
              max={12}
              value={input.avatar.borda_largura}
              onChange={(e) =>
                setInput((prev) => ({
                  ...prev,
                  avatar: { ...prev.avatar, borda_largura: Number(e.target.value) },
                }))
              }
            />
          </div>
          <div className='space-y-1.5'>
            <Label htmlFor='niche-legenda-size'>Legenda — tamanho (24–80px)</Label>
            <Input
              id='niche-legenda-size'
              type='number'
              min={24}
              max={80}
              value={input.legenda.tamanho}
              onChange={(e) =>
                setInput((prev) => ({
                  ...prev,
                  legenda: { ...prev.legenda, tamanho: Number(e.target.value) },
                }))
              }
            />
          </div>
          <div className='space-y-1.5'>
            <Label htmlFor='niche-legenda-pos'>Legenda — posição</Label>
            <Select
              value={input.legenda.posicao}
              onValueChange={(v) =>
                setInput((prev) => ({
                  ...prev,
                  legenda: { ...prev.legenda, posicao: v },
                }))
              }
            >
              <SelectTrigger id='niche-legenda-pos'>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {LEGENDA_POSITIONS.map((p) => (
                  <SelectItem key={p} value={p}>
                    {p}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>

        <DialogFooter className='border-t border-border/60 pt-3'>
          <Button
            variant='outline'
            size='sm'
            onClick={() => onOpenChange(false)}
            disabled={saving}
            className='text-xs h-8 font-medium'
          >
            Cancelar
          </Button>
          <Button
            size='sm'
            onClick={() => void handleSave()}
            disabled={saving}
            className='gap-1.5 text-xs h-8 font-medium'
          >
            {saving && <Loader2 className='size-3.5 animate-spin' />}
            {editing ? 'Salvar mudanças' : 'Criar nicho'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
