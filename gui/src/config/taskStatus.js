import { CircleCheck, CircleClose, Clock, Loading, WarningFilled } from '@element-plus/icons-vue'

export const statusMeta = {
  partial: { label: '部分成功', type: 'warning', icon: WarningFilled },
  canceling: { label: '取消中', type: 'warning', icon: Loading },
  queued: { label: '排队中', type: 'info', icon: Clock },
  running: { label: '处理中', type: 'primary', icon: Loading },
  success: { label: '已完成', type: 'success', icon: CircleCheck },
  failed: { label: '失败', type: 'danger', icon: CircleClose },
  interrupted: { label: '已中断', type: 'warning', icon: WarningFilled },
  canceled: { label: '已取消', type: 'info', icon: CircleClose }
}
