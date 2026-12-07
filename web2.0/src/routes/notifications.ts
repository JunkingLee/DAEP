import { Router, type Request, type Response } from 'express';
import {
  actor,
  events,
  HttpError,
  isAdmin,
  members,
  messages,
  nextMessageSeq,
  notificationPreferences,
  now,
  outbox,
  projectMembers,
  projects,
  recordEvent,
  requireMemberActor,
  requireProjectAccess,
  requireTaskAccess,
  taskProject,
  uuidHex,
} from '../store.js';

export const notificationsRouter = Router();

notificationsRouter.post('/api/v1/messages', (req: Request, res: Response) => {
  const a = actor(req);
  const recipientId = String(req.body?.recipient_member_id ?? '');
  const recipient = members.get(recipientId);
  if (!recipient) throw new HttpError(404, 'Recipient not found');

  const taskId: string | null = req.body?.task_id ? String(req.body.task_id) : null;
  let projectId: string | null = req.body?.project_id ? String(req.body.project_id) : null;
  const title = String(req.body?.title ?? '').trim();
  const content = String(req.body?.content ?? '').trim();
  const messageType = String(req.body?.message_type ?? 'COLLABORATION');
  const priority = String(req.body?.priority ?? 'NORMAL');

  if (!title || title.length > 200 || !content || content.length > 20000) {
    throw new HttpError(422, 'title and content are required');
  }
  if (!['LOW', 'NORMAL', 'HIGH', 'URGENT'].includes(priority)) {
    throw new HttpError(422, 'Invalid priority');
  }

  if (taskId) {
    requireTaskAccess(taskId, a);
    const tidPid = taskProject(taskId);
    if (projectId && projectId !== tidPid) {
      throw new HttpError(400, 'project_id does not match task');
    }
    projectId = tidPid;
  }

  if (!projectId && !isAdmin(a)) {
    throw new HttpError(400, 'project_id is required for project-scoped messages');
  }

  let messageTenant = recipient.tenant_id;
  if (projectId) {
    const project = requireProjectAccess(projectId, a);
    if (recipient.tenant_id !== project.tenant_id) {
      throw new HttpError(400, 'Recipient belongs to a different tenant');
    }
    if (
      !isAdmin(a) &&
      !projectMembers.some((pm) => pm.project_id === projectId && pm.member_id === recipientId)
    ) {
      throw new HttpError(400, 'Recipient is not a project member');
    }
    messageTenant = project.tenant_id;
  }

  const mid = `msg_${uuidHex(12)}`;
  const created = now();
  messages.push({
    seq: nextMessageSeq(),
    id: mid,
    recipient_member_id: recipientId,
    tenant_id: messageTenant,
    task_id: taskId,
    message_type: messageType,
    title,
    content,
    priority,
    status: 'PENDING',
    created_at: created,
    acked_at: null,
    attempts: 0,
    last_attempt_at: null,
  });

  outbox.push({
    id: `obx_${uuidHex(32)}`,
    event_type: 'message.created',
    payload: {
      message_id: mid,
      recipient_member_id: recipientId,
      project_id: projectId,
      task_id: taskId,
      message_type: messageType,
      title,
      content,
      priority,
    },
    status: 'PENDING',
    attempts: 0,
    available_at: created,
    lease_until: null,
    lease_owner: null,
    last_error: null,
    created_at: created,
    sent_at: null,
    tenant_id: messageTenant,
  });

  recordEvent(
    'message.created',
    a.id,
    taskId,
    { message_id: mid, recipient: recipientId },
    null,
    messageTenant
  );
  res.json({ id: mid, status: 'PENDING' });
});

notificationsRouter.get('/api/v1/me/notifications', (req: Request, res: Response) => {
  const a = actor(req);
  const after = Number(req.query.after || 0);
  const limit = Math.max(1, Math.min(Number(req.query.limit || 50), 100));
  const status = String(req.query.status || 'PENDING').toUpperCase();
  if (!['PENDING', 'ACKNOWLEDGED', 'REJECTED', 'ALL'].includes(status)) {
    throw new HttpError(422, 'Unsupported notification status');
  }

  const mine = messages.filter((m) => m.recipient_member_id === a.id);
  const unreadCount = mine.filter((m) => m.status === 'PENDING').length;

  const items = mine
    .filter((m) => (status === 'ALL' ? true : m.status === status) && m.seq > after)
    .sort((x, y) => x.seq - y.seq)
    .slice(0, limit);

  const stamp = now();
  for (const row of items) {
    if (row.status === 'PENDING') {
      row.attempts += 1;
      row.last_attempt_at = stamp;
    }
  }
  res.json({
    items,
    unread_count: unreadCount,
    next_cursor: items.length ? items[items.length - 1].seq : after,
    has_more: items.length === limit,
  });
});

notificationsRouter.post('/api/v1/messages/:mid/ack', (req: Request, res: Response) => {
  const a = actor(req);
  const mid = String(req.params.mid);
  const status = String(req.body?.status ?? 'ACKNOWLEDGED');
  if (status !== 'ACKNOWLEDGED' && status !== 'REJECTED') {
    throw new HttpError(422, 'Invalid acknowledgement status');
  }
  const msg = messages.find((m) => m.id === mid && m.recipient_member_id === a.id);
  if (!msg) throw new HttpError(404, 'Message not found for current member');
  msg.status = status;
  msg.acked_at = now();
  recordEvent('message.acknowledged', a.id, null, { message_id: mid, status });
  res.json({ id: mid, status });
});

notificationsRouter.get('/api/v1/me/notification-preferences', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const pref = notificationPreferences.get(a.id);
  if (!pref) {
    return res.json({
      member_id: a.id,
      collaboration_grant_events: true,
      collaboration_expiry_reminders: true,
      reminder_days: [7, 3, 1],
    });
  }
  return res.json({
    member_id: pref.member_id,
    collaboration_grant_events: pref.collaboration_grant_events,
    collaboration_expiry_reminders: pref.collaboration_expiry_reminders,
    reminder_days: pref.reminder_days,
    updated_at: pref.updated_at,
  });
});

notificationsRouter.put('/api/v1/me/notification-preferences', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const grantEvents = req.body?.collaboration_grant_events ?? true;
  const expiryReminders = req.body?.collaboration_expiry_reminders ?? true;
  const reminderDaysRaw = req.body?.reminder_days ?? [7, 3, 1];
  if (typeof grantEvents !== 'boolean' || typeof expiryReminders !== 'boolean') {
    throw new HttpError(422, 'Notification category preferences must be boolean');
  }
  if (
    !Array.isArray(reminderDaysRaw) ||
    reminderDaysRaw.some((d) => !Number.isInteger(d) || ![1, 3, 7].includes(d)) ||
    new Set(reminderDaysRaw).size !== reminderDaysRaw.length
  ) {
    throw new HttpError(422, 'reminder_days must be a unique subset of [7, 3, 1]');
  }
  const reminderDays = [...reminderDaysRaw].sort((x, y) => y - x);
  const stamp = now();
  const saved = {
    member_id: a.id,
    tenant_id: a.tenant_id,
    collaboration_grant_events: grantEvents,
    collaboration_expiry_reminders: expiryReminders,
    reminder_days: reminderDays,
    updated_at: stamp,
  };
  notificationPreferences.set(a.id, saved);
  res.json({
    member_id: saved.member_id,
    collaboration_grant_events: saved.collaboration_grant_events,
    collaboration_expiry_reminders: saved.collaboration_expiry_reminders,
    reminder_days: saved.reminder_days,
    updated_at: saved.updated_at,
  });
});

notificationsRouter.get('/api/v1/me/notification-delivery', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const status = String(req.query.status || 'ALL').toUpperCase();
  const taskId = req.query.task_id ? String(req.query.task_id) : null;
  const limit = Math.max(1, Math.min(Number(req.query.limit || 50), 200));
  if (!['PENDING', 'ACKNOWLEDGED', 'REJECTED', 'ALL'].includes(status)) {
    throw new HttpError(422, 'Unsupported notification status');
  }
  const items = messages
    .filter(
      (m) =>
        m.recipient_member_id === a.id &&
        (status === 'ALL' || m.status === status) &&
        (!taskId || m.task_id === taskId)
    )
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .slice(0, limit)
    .map((m) => {
      const obx = outbox.find(
        (o) => o.event_type === 'message.created' && o.payload?.message_id === m.id
      );
      const delivery = obx
        ? {
            id: obx.id,
            event_type: obx.event_type,
            status: obx.status,
            attempts: obx.attempts,
            available_at: obx.available_at,
            last_error: obx.last_error,
            created_at: obx.created_at,
            sent_at: obx.sent_at,
          }
        : null;
      return {
        ...m,
        delivery,
        delivery_status: delivery ? delivery.status : 'MISSING',
      };
    });
  res.json({ items, count: items.length, status });
});

notificationsRouter.get('/api/v1/me/notification-audit', (req: Request, res: Response) => {
  const a = actor(req);
  requireMemberActor(a);
  const limit = Math.max(1, Math.min(Number(req.query.limit || 100), 200));
  const allowed = new Set([
    'notification.queued',
    'message.acknowledged',
    'agent.collaboration_grant.reminder_sent',
    'agent.collaboration_grant.expired',
  ]);
  const items = events
    .filter((e) => e.tenant_id === a.tenant_id && allowed.has(e.event_type) && e.actor_member_id === a.id)
    .sort((x, y) => y.created_at.localeCompare(x.created_at))
    .slice(0, limit)
    .map((e) => ({
      ...e,
      payload: JSON.parse(e.payload || '{}'),
    }));
  res.json({ items, count: items.length, limit });
});
