"""Process-local, counted resource gates. One claim per request thread."""
from collections import Counter
from threading import Condition, current_thread


class Deadlock(RuntimeError):
    """Unwind the victim's context managers before retrying any work."""

    def __init__(self, cycle):
        self.cycle = cycle
        super().__init__(" -> ".join(cycle))


def finish_order(available, held, needs):
    """Reduce claims against Work. Return a completion order and the stuck set."""
    work = available.copy()
    remaining = dict(needs)
    order = []
    while remaining:
        ready = next((t for t, need in remaining.items()
                      if all(n <= work[r] for r, n in need.items())), None)
        if ready is None:
            break
        work.update(held[ready])
        del remaining[ready]
        order.append(ready)
    return order, remaining


def wait_cycle(available, held, waiting):
    # A graph cycle alone is insufficient for resources with multiple units.
    # First let all runnable holders finish and return their allocations.
    _, stuck = finish_order(available, held, {
        t: {waiting[t]: 1} if t in waiting else {} for t in held})
    if not stuck:
        return []
    # Each blocked thread requests one unit. After reduction every requested
    # resource has at least one remaining holder. Follow edges to the first loop.
    path, index = [], {}
    t = next(iter(stuck))
    while t not in index:
        index[t] = len(path)
        path.append(t)
        t = next(other for other in stuck if held[other][waiting[t]])
    return path[index[t]:] + [t]


class ResourceManager:
    def __init__(self, capacity, *, avoid=True):
        if not capacity or any(type(n) is not int or n < 1 for n in capacity.values()):
            raise ValueError("invalid capacity")
        self.capacity = Counter(capacity)
        self.available = self.capacity.copy()
        self.avoid = avoid
        self.changed = Condition()
        self.held, self.maximum, self.waiting = {}, {}, {}
        self.victims = {}
        self.avoided = self.recovered = 0

    def snapshot(self):
        with self.changed:
            return dict(available=dict(self.available), capacity=dict(self.capacity),
                        waiting=len(self.waiting), avoided=self.avoided, recovered=self.recovered)

    def gate(self, resource, maximum):
        if resource not in maximum or any(type(n) is not int or not 1 <= n <= self.capacity[r]
                                          for r, n in maximum.items()):
            raise ValueError("invalid claim")
        return Gate(self, resource, Counter(maximum))

    def _grant(self, thread, resource):
        self.available[resource] -= 1
        self.held[thread][resource] += 1
        if self.avoid:
            # Requests holding nothing can always finish last.
            needs = {t: self.maximum[t] - allocation for t, allocation in self.held.items()
                     if any(allocation.values())}
            _, stuck = finish_order(self.available, self.held, needs)
            if stuck:
                self.available[resource] += 1
                self.held[thread][resource] -= 1
                return False
        return True

    def acquire(self, resource, maximum):
        t = current_thread()
        with self.changed:
            if t not in self.held:
                self.held[t] = Counter()
                self.maximum[t] = maximum
            if self.held[t][resource] >= self.maximum[t][resource]:
                raise ValueError("request exceeds declared maximum")
            deferred = False
            try:
                while True:
                    if t in self.victims:
                        raise Deadlock(self.victims.pop(t))
                    if self.available[resource]:
                        if self._grant(t, resource):
                            return
                        if not deferred:
                            self.avoided += 1
                            deferred = True
                    if t not in self.waiting:
                        self.waiting[t] = resource
                        self.changed.notify_all()
                    if any(self.held[t].values()) and not self.victims:
                        cycle = wait_cycle(self.available, self.held, self.waiting)
                        if cycle:
                            # Cancel the newest waiter in the cycle. Only its own
                            # thread can safely release locks during stack unwind.
                            victim = next(w for w in reversed(self.waiting) if w in cycle)
                            self.victims[victim] = [w.name for w in cycle]
                            self.recovered += 1
                            self.changed.notify_all()
                            continue
                    self.changed.wait()
            finally:
                self.waiting.pop(t, None)
                if not any(self.held[t].values()):
                    del self.held[t], self.maximum[t]

    def release(self, resource):
        t = current_thread()
        with self.changed:
            if t not in self.held or not self.held[t][resource]:
                raise RuntimeError("resource not owned")
            self.held[t][resource] -= 1
            self.available[resource] += 1
            if not any(self.held[t].values()):
                del self.held[t], self.maximum[t]
            self.changed.notify_all()


class Gate:
    """The outermost gate declares the maximum for all nested acquisitions."""
    def __init__(self, manager, resource, maximum):
        self.manager, self.resource, self.maximum = manager, resource, maximum

    def __enter__(self):
        self.manager.acquire(self.resource, self.maximum)
        return self

    def __exit__(self, *_):
        self.manager.release(self.resource)


def upload_gates(lanes=6, *, avoid=True):
    manager = ResourceManager({"upload": lanes, "registration": 1}, avoid=avoid)
    claim = {"upload": 1, "registration": 1}
    # Standalone metadata edits never need an upload lane.
    return manager.gate("upload", claim), manager.gate("registration", {"registration": 1})
