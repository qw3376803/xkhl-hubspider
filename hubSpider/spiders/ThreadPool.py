#!/usr/bin/env python
# -*- coding:utf-8 -*-

import contextlib
import queue
import threading


# 线程池关闭时投递到队列中的哨兵对象。
StopEvent = object()


class ThreadPool:
    """
    一个轻量级线程池，适合当前项目这种 I/O 密集型抓取和下载任务。

    设计目标很简单：
    1. 固定数量的 worker 从队列中取任务。
    2. 支持提交任务、关闭线程池、等待所有任务完成。
    3. 尽量少改原有调用方式，方便现有脚本继续使用。
    """

    def __init__(self, max_num):
        self.q = queue.Queue()
        self.max_num = max_num

        # terminal=True 表示强制终止，不再处理后续任务。
        self.terminal = False

        # generate_list 保存已经创建的线程对象，便于 close() 时 join。
        self.generate_list = []

        # free_list 只是一个运行态观察指标，表示当前处于空闲状态的线程。
        self.free_list = []

        # run_sum_time 用于兼容旧代码中的统计逻辑。
        self.run_sum_time = 0

        self._state_lock = threading.Lock()

    def run(self, func, args, callback=None):
        """
        提交一个任务到线程池。

        :param func: 任务函数
        :param args: 任务函数参数，要求为元组
        :param callback: 可选回调，签名为 callback(task_count, status, result)
        """
        if self.terminal:
            return True

        with self._state_lock:
            if len(self.free_list) == 0 and len(self.generate_list) < self.max_num:
                self.generate_thread()

        self.q.put((func, args, callback))
        self.run_sum_time += 1
        return None

    def generate_thread(self):
        """
        创建一个 worker 线程。
        """
        t = threading.Thread(target=self.call)
        t.daemon = True
        self.generate_list.append(t)
        t.start()

    def call(self):
        """
        worker 主循环：不断从队列取任务并执行。
        """
        current_thread = threading.current_thread()

        while True:
            event = self.q.get()
            if event is StopEvent:
                self.q.task_done()
                break

            func, arguments, callback = event
            try:
                result = func(*arguments)
                status = True
            except Exception as exc:  # noqa: BLE001 - 这里需要兜底记录任务异常
                status = False
                result = exc

            if callback is not None:
                try:
                    callback(self.run_sum_time, status, result)
                except Exception:
                    # 回调失败不影响线程池主流程。
                    pass

            self.q.task_done()

            if self.terminal:
                break

            with self.worker_state(self.free_list, current_thread):
                continue

    def close(self):
        """
        正常关闭线程池：
        1. 等待任务队列消费完；
        2. 给每个 worker 投递一个停止信号；
        3. 等待所有 worker 退出。
        """
        self.q.join()

        worker_count = len(self.generate_list)
        for _ in range(worker_count):
            self.q.put(StopEvent)

        for thread in list(self.generate_list):
            thread.join()

        self.generate_list.clear()
        self.free_list.clear()

    def terminate(self):
        """
        强制终止线程池。
        当前版本只设置终止标记并尽快唤醒 worker，
        已经在执行中的任务无法被中断，只能等其自然结束。
        """
        self.terminal = True

        for _ in range(len(self.generate_list)):
            self.q.put(StopEvent)

        for thread in list(self.generate_list):
            thread.join()

        self.generate_list.clear()
        self.free_list.clear()

    @contextlib.contextmanager
    def worker_state(self, free_list, current_thread):
        """
        在阻塞等待新任务期间，把当前线程标记为“空闲”。
        """
        with self._state_lock:
            if current_thread not in free_list:
                free_list.append(current_thread)
        try:
            yield
        finally:
            with self._state_lock:
                if current_thread in free_list:
                    free_list.remove(current_thread)
