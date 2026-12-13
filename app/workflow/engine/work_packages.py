"""Work Package parent/child status synchronization services."""


def build_work_package_services(*, now, event):
    def sync_work_package_parent(c,child_task_id,actor_member_id,trigger):
        """Keep a work-package parent truthful without bypassing its human review gate."""
        package=c.execute('SELECT id,parent_task_id FROM task_work_packages WHERE child_task_id=? AND status=\'ACTIVE\'',(child_task_id,)).fetchone()
        if not package:
            return None
        rows=c.execute("""SELECT t.id,t.status,t.progress FROM task_work_packages w
            JOIN tasks t ON t.id=w.child_task_id
            WHERE w.parent_task_id=? AND w.status='ACTIVE'""",(package['parent_task_id'],)).fetchall()
        if not rows:
            return None
        statuses=[x['status'] for x in rows]
        total=len(rows)
        done=sum(1 for status in statuses if status=='DONE')
        blocked=sum(1 for status in statuses if status=='BLOCKED')
        ready_for_parent_review=all(status=='DONE' for status in statuses)
        average=round(sum(int(x['progress'] or 0) for x in rows)/total)
        parent=c.execute('SELECT status,progress FROM tasks WHERE id=?',(package['parent_task_id'],)).fetchone()
        if not parent or parent['status']=='DONE':
            return None
        if blocked:
            target='BLOCKED'
            progress=min(99,average)
        elif parent['status']=='REVIEW' and ready_for_parent_review:
            target='REVIEW'
            progress=100
        elif done==total:
            target='REVIEW' if parent['status']=='REVIEW' else 'IN_PROGRESS'
            progress=100 if target=='REVIEW' else 90
        else:
            target='IN_PROGRESS' if any(s in ('IN_PROGRESS','REVIEW','DONE') for s in statuses) else 'READY'
            progress=min(90,average)
            if parent['status']=='REVIEW':
                target='IN_PROGRESS'
        if parent['status']==target and int(parent['progress'] or 0)==progress:
            return {'parent_task_id':package['parent_task_id'],'status':target,'progress':progress,'changed':False}
        stamp=now()
        c.execute('UPDATE tasks SET status=?,progress=?,updated_at=? WHERE id=? AND status!=\'DONE\'',
            (target,progress,stamp,package['parent_task_id']))
        event(c,'task.work_packages.parent_synced',actor_member_id,package['parent_task_id'],{
            'parent_task_id':package['parent_task_id'],'trigger_task_id':child_task_id,
            'trigger':trigger,'previous_status':parent['status'],'status':target,
            'previous_progress':parent['progress'],'progress':progress,
            'work_package_count':total,'done_count':done,'blocked_count':blocked})
        return {'parent_task_id':package['parent_task_id'],'status':target,'progress':progress,'changed':True}

    return {"sync_work_package_parent": sync_work_package_parent}
