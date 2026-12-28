    const WINK_COURSE_COLORS = window.WINK_CALENDAR_DATA.courseColors;
    const PERSONAL_ITEM_CATEGORIES = window.WINK_CALENDAR_DATA.personalItemCategories;
    const PERSONAL_ITEM_COLORS = window.WINK_CALENDAR_DATA.personalItemColors;

    let allDeadlines = [];
    let deadlinesByDate = {};
    let courseColors = {};
    let selectedCourse = null; // null = show every class; otherwise filters the grid, day panel, and Semester View to just this course
    let viewYear, viewMonth;

    function colorForCourse(course) {
      if (!(course in courseColors)) {
        courseColors[course] = winkColorForCourse(course, WINK_COURSE_COLORS);
      }
      return courseColors[course];
    }

    function itemColor(it) {
      return it.color || colorForCourse(it.course);
    }

    function pad(n) { return String(n).padStart(2, '0'); }
    // Uses the browser's LOCAL date components (getFullYear/getMonth/getDate),
    // never new Date().toISOString() — toISOString() converts to UTC first,
    // which silently shows tomorrow's date (and highlights the wrong day as
    // "today") for any student west of UTC once it's already past midnight
    // UTC but still today locally — true for Mountain time for
    // several hours every single evening.
    function localTodayStr() {
      const n = new Date();
      return `${n.getFullYear()}-${pad(n.getMonth() + 1)}-${pad(n.getDate())}`;
    }

    function applyPendingBackgrounds(root) {
      root.querySelectorAll('[data-bg]').forEach(el => {
        el.style.background = el.dataset.bg;
        el.removeAttribute('data-bg');
      });
      root.querySelectorAll('[data-fg]').forEach(el => {
        el.style.color = el.dataset.fg;
        el.removeAttribute('data-fg');
      });
    }

    document.getElementById('cal-days').addEventListener('click', function(e) {

      const check = e.target.closest('.cal-chip-check');
      if (check) {
        e.stopPropagation();
        toggleDeadlineCompleted(check.dataset.id, check.dataset.completed === 'true');
        return;
      }
      const cell = e.target.closest('[data-date]');
      if (cell) openDayPanel(cell.dataset.date);
    });
    document.getElementById('cal-days').addEventListener('keydown', function(e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const check = e.target.closest('.cal-chip-check');
      if (check) {
        e.preventDefault(); e.stopPropagation();
        toggleDeadlineCompleted(check.dataset.id, check.dataset.completed === 'true');
        return;
      }
      const cell = e.target.closest('[data-date]');
      if (cell) { e.preventDefault(); openDayPanel(cell.dataset.date); }
    });

    async function toggleDeadlineCompleted(id, currentlyCompleted) {
      try {
        const res = await fetch(`/deadlines/${id}/complete`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ completed: !currentlyCompleted }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          alert((data && data.error) || 'Could not save — please try again.');
          return;
        }
        deadlinesByDate = {};
        courseColors = {};
        allDeadlines = data.deadlines || [];
        allDeadlines.forEach(d => {
          if (!d.due_date) return;
          (deadlinesByDate[d.due_date] = deadlinesByDate[d.due_date] || []).push(d);
          if (!d.is_personal) colorForCourse(d.course); // personal items aren't courses — keep them out of the course legend/color cycle entirely
        });
        renderLegend();
        renderCalendar();
        if (currentPanelDate && deadlinesByDate[currentPanelDate]) openDayPanel(currentPanelDate);
      } catch (e) {
        console.error('toggleDeadlineCompleted error', e);
        alert('Network error — please try again.');
      }
    }

    function renderLegend() {
      const legend = document.getElementById('legend');
      const hint = document.getElementById('legend-hint');
      // Only this semester's classes. Finished ones from earlier semesters
      // stay on the calendar but aren't listed here.
      const current = new Set(allDeadlines.filter(d => d.due_date && !d.is_personal && !d.closed).map(d => d.course));
      const courses = Object.keys(courseColors).filter(c => current.has(c));
      if (courses.length === 0) {
        legend.innerHTML = '';
        hint.style.display = 'none';
        return;
      }
      hint.style.display = '';
      legend.innerHTML = courses.map(c => {
        const selected = c === selectedCourse;
        return `<div class="legend-item${selected ? ' legend-item-selected' : ''}" data-course="${escapeHtml(c)}" role="button" tabindex="0" aria-pressed="${selected ? 'true' : 'false'}" style="cursor:pointer;">
          <span class="legend-dot" data-bg="${courseColors[c]}"></span>
          <span data-fg="${courseColors[c]}" style="font-weight:700;">${escapeHtml(c)}</span>
        </div>`;
      }).join('');
      applyPendingBackgrounds(legend);
    }

    // Toggling the same course off returns to showing every class; picking a
    // different course switches the filter straight to that one. Re-renders
    // everything that depends on the current course selection so the legend
    // highlight, month grid, and (if open) Semester View all stay in sync.
    function selectCourse(course) {
      selectedCourse = (selectedCourse === course) ? null : course;
      renderLegend();
      renderCalendar();
      // currentPanelDate stays set to whatever day was last opened even
      // after the panel is closed (closeDayPanel() never clears it), so
      // this must check whether the panel is ACTUALLY open right now —
      // otherwise picking a class from the legend would reopen a leftover
      // day popup the student had already closed, which looked exactly
      // like clicking a class name popping open an unrelated date/assignment.
      if (currentPanelDate && document.getElementById('day-panel').classList.contains('open')) {
        openDayPanel(currentPanelDate);
      }
      if (document.getElementById('semester-view-modal').classList.contains('open')) renderSemesterView();
    }

    document.getElementById('legend').addEventListener('click', function(e) {
      const item = e.target.closest('.legend-item');
      if (item) selectCourse(item.dataset.course);
    });
    document.getElementById('legend').addEventListener('keydown', function(e) {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const item = e.target.closest('.legend-item');
      if (item) { e.preventDefault(); selectCourse(item.dataset.course); }
    });

    // Shared by the month grid, the day panel, and Semester View so "show
    // just this class" always means the same thing everywhere on the page.
    // Personal (non-course) items aren't "that class's assignments," so
    // they're hidden whenever a specific course is selected.
    function itemsForCourseFilter(items) {
      if (!selectedCourse) return items;
      return items.filter(it => !it.is_personal && it.course === selectedCourse);
    }

    function renderCalendar() {
      document.getElementById('month-label').textContent =
        new Date(viewYear, viewMonth, 1).toLocaleString('default', { month: 'long', year: 'numeric' });

      const firstOfMonth = new Date(viewYear, viewMonth, 1);
      const startDow = firstOfMonth.getDay();
      const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
      const daysInPrevMonth = new Date(viewYear, viewMonth, 0).getDate();

      const todayStr = localTodayStr();
      const cells = [];

      for (let i = 0; i < startDow; i++) {
        const d = daysInPrevMonth - startDow + i + 1;
        cells.push({ day: d, otherMonth: true, dateStr: null });
      }

      for (let d = 1; d <= daysInMonth; d++) {
        const dateStr = `${viewYear}-${pad(viewMonth+1)}-${pad(d)}`;
        cells.push({ day: d, otherMonth: false, dateStr });
      }

      while (cells.length % 7 !== 0) {
        cells.push({ day: cells.length - startDow - daysInMonth + 1, otherMonth: true, dateStr: null });
      }

      const wrap = document.getElementById('cal-days');
      wrap.innerHTML = cells.map(cell => {
        const items = cell.dateStr ? itemsForCourseFilter(deadlinesByDate[cell.dateStr] || []) : [];
        const isToday = cell.dateStr === todayStr;
        const chips = items.slice(0, 3).map(it => {
          const bg = itemColor(it);
          const fg = winkTextColorForBg(bg);

          return `<div class="cal-chip${it.completed ? ' completed' : ''}" data-bg="${bg}" data-fg="${fg}" title="${escapeHtml(it.title)}">
            <span class="cal-chip-check" data-id="${it.id}" data-completed="${it.completed ? 'true' : 'false'}" role="checkbox" aria-checked="${it.completed ? 'true' : 'false'}" aria-label="Mark ${escapeHtml(it.title)} as ${it.completed ? 'not completed' : 'completed'}" tabindex="0">${it.completed ? '✓' : ''}</span>
            <span class="cal-chip-text">${escapeHtml(it.title)}</span>
          </div>`;
        }).join('');
        const more = items.length > 3 ? `<div class="cal-more">+${items.length - 3} more</div>` : '';
        // Mobile shows this dot row instead of the full chips (see the
        // 720px media query in calendar.css) — a day cell that size can't
        // fit readable chip text, but a colored dot per item (using each
        // item's real course color, same as the desktop chips) is still
        // enough to see at a glance that something's due and how much.
        const dotItems = items.slice(0, 8);
        const dots = dotItems.map(it => `<span class="cal-item-dot" data-bg="${itemColor(it)}" title="${escapeHtml(it.title)}"></span>`).join('');
        const dotsOverflow = items.length > 8 ? `<span class="cal-item-dot-more">+${items.length - 8}</span>` : '';
        const dotsRow = items.length ? `<div class="cal-item-dots">${dots}${dotsOverflow}</div>` : '';
        const classes = ['cal-day'];
        if (cell.otherMonth) classes.push('other-month');
        if (isToday) classes.push('today');
        let interactiveAttrs = '';
        if (cell.dateStr) {
          const label = `${cell.day}${isToday ? ', today' : ''}${items.length ? `, ${items.length} item${items.length !== 1 ? 's' : ''} due` : ', nothing due'}`;
          interactiveAttrs = `data-date="${cell.dateStr}" tabindex="0" role="button" aria-label="${escapeHtml(label)}"`;
        }
        return `<div class="${classes.join(' ')}" ${interactiveAttrs}>
          <div class="cal-day-num">${cell.day}</div>
          ${dotsRow}
          ${chips}${more}
        </div>`;
      }).join('');
      applyPendingBackgrounds(wrap);
    }


    // Semester View: the whole semester at once, as a row of actual mini
    // month calendars (weekday header + day grid, same shape as the full
    // calendar above) rather than a flat list — so it reads as "the
    // calendar, zoomed out" instead of a different kind of view. Each
    // real day is clickable (same as the full calendar), jumping to that
    // date on the month grid and opening its day panel, which is still
    // where the actual confirm/correct/edit controls live.
    function monthsInRange(startYear, startMonth, endYear, endMonth) {
      const months = [];
      let y = startYear, m = startMonth;
      while (y < endYear || (y === endYear && m <= endMonth)) {
        months.push({ year: y, month: m });
        m++;
        if (m > 11) { m = 0; y++; }
      }
      return months;
    }

    function buildMiniMonthGrid(year, month, itemsByDate) {
      const firstOfMonth = new Date(year, month, 1);
      const startDow = firstOfMonth.getDay();
      const daysInMonth = new Date(year, month + 1, 0).getDate();
      const monthLabel = firstOfMonth.toLocaleDateString('default', { month: 'long', year: 'numeric' });
      const todayStr = localTodayStr();

      const cells = [];
      for (let i = 0; i < startDow; i++) cells.push(null);
      for (let d = 1; d <= daysInMonth; d++) cells.push({ day: d, dateStr: `${year}-${pad(month + 1)}-${pad(d)}` });
      while (cells.length % 7 !== 0) cells.push(null);

      const weekdayRow = ['S', 'M', 'T', 'W', 'T', 'F', 'S']
        .map(d => `<div class="sv-weekday">${d}</div>`).join('');

      const dayCells = cells.map(cell => {
        if (!cell) return `<div class="sv-day sv-day-empty"></div>`;
        const items = itemsByDate[cell.dateStr] || [];
        const isToday = cell.dateStr === todayStr;
        const dots = items.slice(0, 4).map(it =>
          `<span class="sv-dot" data-bg="${itemColor(it)}" title="${escapeHtml(it.title)}"></span>`
        ).join('');
        const more = items.length > 4 ? `<span class="sv-more">+${items.length - 4}</span>` : '';
        const classes = ['sv-day'];
        if (isToday) classes.push('sv-today');
        if (items.length) classes.push('sv-has-items');
        const label = `${cell.day}${isToday ? ', today' : ''}${items.length ? `, ${items.length} item${items.length !== 1 ? 's' : ''} due` : ', nothing due'}`;
        return `<div class="${classes.join(' ')}" data-date="${cell.dateStr}" role="button" tabindex="0" aria-label="${escapeHtml(label)}">
          <div class="sv-day-num">${cell.day}</div>
          <div class="sv-dots">${dots}${more}</div>
        </div>`;
      }).join('');

      return `<div class="sv-month">
        <h3 class="sv-month-label">${escapeHtml(monthLabel)}</h3>
        <div class="sv-weekdays">${weekdayRow}</div>
        <div class="sv-grid">${dayCells}</div>
      </div>`;
    }

    function currentSemesterEndMonth() {
      // Approximates the current semester's last month so the Semester
      // View always runs through the end of term, even if no deadlines
      // fall that late yet: Fall (Aug-Dec) ends in December, Spring
      // (Jan-May) ends in May, Summer (Jun-Jul) ends in August.
      const now = new Date();
      const y = now.getFullYear();
      const m = now.getMonth(); // 0-indexed
      if (m >= 7) return { year: y, month: 11 };
      if (m <= 4) return { year: y, month: 4 };
      return { year: y, month: 7 };
    }

    function renderSemesterView() {
      const title = document.getElementById('semester-view-title');
      title.textContent = selectedCourse ? `Semester View — ${selectedCourse}` : 'Semester View';

      const body = document.getElementById('semester-view-body');
      const items = itemsForCourseFilter(allDeadlines.filter(it => it.due_date && !it.closed));

      if (items.length === 0) {
        body.innerHTML = selectedCourse
          ? `<div class="day-empty">No assignments found for ${escapeHtml(selectedCourse)} this semester.</div>`
          : '<div class="day-empty">Nothing on the calendar yet.</div>';
        return;
      }

      const itemsByDate = {};
      items.forEach(it => { (itemsByDate[it.due_date] = itemsByDate[it.due_date] || []).push(it); });

      const dates = items.map(it => it.due_date).sort();
      // Start at this semester's first class assignment (or today), so old
      // personal items don't stretch the view back over past semesters.
      const firstClass = items.filter(it => !it.is_personal).map(it => it.due_date).sort()[0];
      const today = new Date();
      const thisMonth = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-01`;
      const [startYear, startMonth1] = (firstClass || thisMonth).split('-').map(Number);
      const [lastYear, lastMonth1] = dates[dates.length - 1].split('-').map(Number);
      const semesterEnd = currentSemesterEndMonth();
      const latestFromItems = lastYear * 12 + (lastMonth1 - 1);
      const semesterEndValue = semesterEnd.year * 12 + semesterEnd.month;
      const endValue = Math.max(latestFromItems, semesterEndValue);
      const endYear = Math.floor(endValue / 12);
      const endMonth1 = (endValue % 12) + 1;
      const months = monthsInRange(startYear, startMonth1 - 1, endYear, endMonth1 - 1);

      body.innerHTML = `<div class="sv-months-wrap">${
        months.map(({ year, month }) => buildMiniMonthGrid(year, month, itemsByDate)).join('')
      }</div>`;

      body.querySelectorAll('.sv-day[data-date]').forEach(el => {
        el.addEventListener('click', () => jumpToDayFromSemesterView(el.dataset.date));
        el.addEventListener('keydown', e => {
          if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); jumpToDayFromSemesterView(el.dataset.date); }
        });
      });
      applyPendingBackgrounds(body);
    }

    function jumpToDayFromSemesterView(dateStr) {
      closeSemesterView();
      const [y, m] = dateStr.split('-').map(Number);
      viewYear = y; viewMonth = m - 1;
      renderCalendar();
      openDayPanel(dateStr);
    }

    let semesterViewLastFocus = null;

    function openSemesterView() {
      semesterViewLastFocus = document.activeElement;
      renderSemesterView();
      document.getElementById('semester-view-modal').classList.add('open');
      document.addEventListener('keydown', handleSemesterViewKeydown);
      requestAnimationFrame(() => document.querySelector('#semester-view-modal .day-panel-close').focus());
    }

    function closeSemesterView() {
      document.getElementById('semester-view-modal').classList.remove('open');
      document.removeEventListener('keydown', handleSemesterViewKeydown);
      if (semesterViewLastFocus) semesterViewLastFocus.focus();
    }

    function handleSemesterViewKeydown(e) {
      if (e.key === 'Escape') closeSemesterView();
    }

    let dayPanelLastFocus = null;

    let currentPanelDate = null;

    function openDayPanel(dateStr) {
      currentPanelDate = dateStr;
      const items = itemsForCourseFilter(deadlinesByDate[dateStr] || []);
      const dateObj = new Date(dateStr + 'T00:00:00');
      document.getElementById('day-panel-title').textContent =
        dateObj.toLocaleDateString('default', { weekday: 'long', month: 'long', day: 'numeric' });
      const body = document.getElementById('day-panel-body');
      if (items.length === 0) {
        body.innerHTML = selectedCourse
          ? `<div class="day-empty">Nothing due for ${escapeHtml(selectedCourse)} this day.</div>`
          : '<div class="day-empty">Nothing due this day.</div>';
      } else {
        body.innerHTML = items.map(it => {
          const status = it.status || 'detected';
          const statusLabel = status === 'confirmed' ? 'Confirmed'
            : status === 'corrected' ? 'Corrected'
            : status === 'superseded' ? 'Dismissed'
            : 'Unconfirmed — AI-detected';
          const snippet = it.source_snippet
            ? `<div class="day-item-snippet">Found in: “${escapeHtml(it.source_snippet)}”</div>` : '';
          const actions = it.is_personal ? `
            <div class="day-item-actions" data-id="${it.id}">
              <button data-action="show-edit-personal">✎ Edit</button>
              <button data-action="delete-personal">🗑 Delete</button>
              ${it.series_id ? '<button data-action="delete-series">Delete whole series</button>' : ''}
            </div>
            <div class="day-item-edit-form" data-id="${it.id}">
              <input type="text" data-field="title" value="${escapeHtml(it.title)}" aria-label="Title">
              <select data-field="category" aria-label="Category">
                ${PERSONAL_ITEM_CATEGORIES.map(c =>
                  `<option value="${escapeHtml(c)}"${c === it.course ? ' selected' : ''}>${escapeHtml(c)}</option>`
                ).join('')}
              </select>
              <input type="date" data-field="due_date" value="${it.due_date || ''}" aria-label="Date">
              <select data-field="color" aria-label="Color">
                ${PERSONAL_ITEM_COLORS.map(c =>
                  `<option value="${c.hex}"${c.hex === it.color ? ' selected' : ''}>${escapeHtml(c.name)}</option>`
                ).join('')}
              </select>
              ${it.series_id ? `
                <label class="day-item-edit-series">
                  <input type="checkbox" data-field="apply_to_series">
                  Apply title/category/color to entire series
                </label>` : ''}
              <button class="primary" data-action="save-edit-personal">Save</button>
            </div>` : status === 'detected' ? `
            <div class="day-item-actions" data-id="${it.id}">
              <button class="primary" data-action="confirm">✓ Confirm</button>
              <button data-action="show-correct">✎ Correct</button>
              <button data-action="dismiss">✕ Dismiss</button>
            </div>
            <div class="day-item-correct-form" data-id="${it.id}">
              <input type="text" data-field="title" value="${escapeHtml(it.title)}" aria-label="Corrected title">
              <input type="date" data-field="due_date" value="${it.due_date || ''}" aria-label="Corrected due date">
              <button class="primary" data-action="save-correct">Save</button>
            </div>` : status === 'corrected' ? `
            <div class="day-item-actions" data-id="${it.id}">
              <button data-action="restore-original">↺ Restore original</button>
              <button data-action="show-correct">✎ Edit correction</button>
              <button data-action="dismiss">✕ Dismiss</button>
            </div>
            <div class="day-item-correct-form" data-id="${it.id}">
              <input type="text" data-field="title" value="${escapeHtml(it.title)}" aria-label="Corrected title">
              <input type="date" data-field="due_date" value="${it.due_date || ''}" aria-label="Corrected due date">
              <button class="primary" data-action="save-correct">Save</button>
            </div>` : status === 'superseded' ? `
            <div class="day-item-actions" data-id="${it.id}">
              <button data-action="restore-original">↺ Restore</button>
            </div>` : '';
          return `
          <div class="day-item${it.completed ? ' completed' : ''}">
            <label class="day-item-check-wrap" aria-label="Mark ${escapeHtml(it.title)} as ${it.completed ? 'not completed' : 'completed'}">
              <input type="checkbox" class="day-item-check" data-id="${it.id}" data-completed="${it.completed ? 'true' : 'false'}" ${it.completed ? 'checked' : ''}>
            </label>
            <span class="day-item-dot" data-bg="${itemColor(it)}"></span>
            <div style="flex:1; min-width:0;">
              <div class="day-item-title">${escapeHtml(it.title)}</div>
              <div class="day-item-course" data-fg="${itemColor(it)}" style="font-weight:700;">${escapeHtml(it.course)}</div>
              ${it.is_personal ? '' : `<span class="day-item-status ${status}">${statusLabel}</span>`}
              ${snippet}
              ${it.document_id ? `<a href="/documents#doc-row-${it.document_id}" class="day-item-doc-link">📄 ${escapeHtml(it.document_name || 'View source document')}</a>` : ''}
              ${actions}
            </div>
          </div>`;
        }).join('');
        applyPendingBackgrounds(body);
      }
      dayPanelLastFocus = document.activeElement;
      document.getElementById('day-panel').classList.add('open');
      document.addEventListener('keydown', handleDayPanelKeydown);

      requestAnimationFrame(() => document.querySelector('.day-panel-close').focus());
    }

    document.getElementById('day-panel-body').addEventListener('change', function(e) {
      const check = e.target.closest('.day-item-check');
      if (!check) return;
      toggleDeadlineCompleted(check.dataset.id, check.dataset.completed === 'true');
    });

    document.getElementById('day-panel-body').addEventListener('click', async function(e) {
      const btn = e.target.closest('button[data-action]');
      if (!btn) return;
      const action = btn.dataset.action;
      const container = btn.closest('[data-id]');
      const id = container && container.dataset.id;
      if (!id) return;

      if (action === 'show-correct') {
        const form = container.parentElement.querySelector('.day-item-correct-form');
        if (form) form.classList.add('open');
        return;
      }
      if (action === 'confirm') {
        await sendDeadlineStatus(id, 'confirmed');
        return;
      }
      if (action === 'dismiss') {
        if (!window.confirm('Dismiss this deadline? It will stop appearing in reminders.')) return;
        await sendDeadlineStatus(id, 'superseded');
        return;
      }
      if (action === 'restore-original') {
        if (!window.confirm('Restore this item as it was first detected?')) return;
        await sendDeadlineStatus(id, 'detected');
        return;
      }
      if (action === 'delete-personal') {
        if (!window.confirm('Delete this item?')) return;
        await deletePersonalItem(id, false);
        return;
      }
      if (action === 'delete-series') {
        if (!window.confirm('Delete every occurrence of this recurring item?')) return;
        await deletePersonalItem(id, true);
        return;
      }
      if (action === 'show-edit-personal') {
        const form = container.parentElement.querySelector('.day-item-edit-form');
        if (form) form.classList.add('open');
        return;
      }
      if (action === 'save-edit-personal') {
        const form = container;
        const title = form.querySelector('[data-field="title"]').value.trim();
        const category = form.querySelector('[data-field="category"]').value;
        const dueDate = form.querySelector('[data-field="due_date"]').value;
        const color = form.querySelector('[data-field="color"]').value;
        const applyCheckbox = form.querySelector('[data-field="apply_to_series"]');
        const applyToSeries = applyCheckbox ? applyCheckbox.checked : false;
        if (!title || !category || !dueDate) { alert('Title, category, and date are required.'); return; }
        await savePersonalItemEdit(id, title, category, dueDate, color, applyToSeries);
        return;
      }
      if (action === 'save-correct') {
        const form = container;
        const title = form.querySelector('[data-field="title"]').value.trim();
        const dueDate = form.querySelector('[data-field="due_date"]').value;
        if (!title || !dueDate) { alert('Title and due date are required.'); return; }
        await sendDeadlineStatus(id, 'corrected', title, dueDate);
        return;
      }
    });

    async function sendDeadlineStatus(id, status, title, dueDate) {
      try {
        const res = await fetch(`/deadlines/${id}/confirm`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ status, title, due_date: dueDate }),
        });
        if (!res.ok) { alert('Could not save — please try again.'); return; }
        const updated = await res.json();
        await reloadDeadlines();
        openDayPanel((updated && updated.due_date) || currentPanelDate);
      } catch (e) {
        console.error('sendDeadlineStatus error', e);
        alert('Network error — please try again.');
      }
    }

    async function deletePersonalItem(id, deleteSeries) {
      try {
        const res = await fetch(`/personal-items/${id}${deleteSeries ? '?series=true' : ''}`, {
          method: 'DELETE',
        });
        if (!res.ok) { alert('Could not delete — please try again.'); return; }
        deadlinesByDate = {};
        courseColors = {};
        const data = await res.json();
        allDeadlines = data.deadlines || [];
        allDeadlines.forEach(d => {
          if (!d.due_date) return;
          (deadlinesByDate[d.due_date] = deadlinesByDate[d.due_date] || []).push(d);
          if (!d.is_personal) colorForCourse(d.course); // personal items aren't courses — keep them out of the course legend/color cycle entirely
        });
        renderLegend();
        renderCalendar();

        if (!deadlinesByDate[currentPanelDate] || !deadlinesByDate[currentPanelDate].length) {
          closeDayPanel();
        } else {
          openDayPanel(currentPanelDate);
        }
      } catch (e) {
        console.error('deletePersonalItem error', e);
        alert('Network error — please try again.');
      }
    }

    async function savePersonalItemEdit(id, title, category, dueDate, color, applyToSeries) {
      try {
        const res = await fetch(`/personal-items/${id}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title, category, due_date: dueDate, color, apply_to_series: applyToSeries }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          alert((data && data.error) || 'Could not save — please try again.');
          return;
        }
        deadlinesByDate = {};
        courseColors = {};
        allDeadlines = data.deadlines || [];
        allDeadlines.forEach(d => {
          if (!d.due_date) return;
          (deadlinesByDate[d.due_date] = deadlinesByDate[d.due_date] || []).push(d);
          if (!d.is_personal) colorForCourse(d.course); // personal items aren't courses — keep them out of the course legend/color cycle entirely
        });
        renderLegend();
        renderCalendar();
        openDayPanel(dueDate);
      } catch (e) {
        console.error('savePersonalItemEdit error', e);
        alert('Network error — please try again.');
      }
    }

    async function reloadDeadlines() {
      try {
        const res = await fetch('/calendar-data');
        const data = await res.json();
        allDeadlines = data.deadlines || [];
      } catch (e) {
        console.error('calendar-data fetch error', e);
        allDeadlines = [];
      }
      deadlinesByDate = {};
      allDeadlines.forEach(d => {
        if (!d.due_date) return;
        (deadlinesByDate[d.due_date] = deadlinesByDate[d.due_date] || []).push(d);
        if (!d.is_personal) colorForCourse(d.course); // personal items aren't courses — keep them out of the course legend/color cycle entirely
      });
      renderLegend();
      renderCalendar();
    }

    function closeDayPanel() {
      document.getElementById('day-panel').classList.remove('open');
      document.removeEventListener('keydown', handleDayPanelKeydown);
      if (dayPanelLastFocus) { dayPanelLastFocus.focus(); dayPanelLastFocus = null; }
      // Without this, currentPanelDate kept pointing at whatever day was
      // last viewed even after the panel was closed, so anything that
      // checked "if (currentPanelDate)" to mean "the panel is open" — e.g.
      // selecting a class from the legend, or checking off an item's
      // checkbox directly from the month grid — would unexpectedly pop
      // the day panel back open for a day the student had already closed
      // and moved on from.
      currentPanelDate = null;
    }

    function handleDayPanelKeydown(e) {
      if (e.key === 'Escape') { closeDayPanel(); return; }
      if (e.key !== 'Tab') return;

      const card = document.querySelector('.day-panel-card');
      const focusable = card.querySelectorAll('button, a[href]');
      if (focusable.length === 0) return;
      const first = focusable[0], last = focusable[focusable.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    }

    function changeMonth(delta) {
      viewMonth += delta;
      if (viewMonth < 0) { viewMonth = 11; viewYear--; }
      if (viewMonth > 11) { viewMonth = 0; viewYear++; }
      renderCalendar();
    }

    // Swipe left/right on the calendar grid to move between months —
    // mainly for mobile, where the prev/next arrow buttons are small and
    // swiping is the more natural gesture. Only reacts to a mostly-
    // horizontal drag (checked against the vertical distance) so it
    // doesn't hijack an ordinary vertical page scroll that happens to
    // start on the grid, and requires a minimum distance so a tap or a
    // small wobble doesn't get misread as a swipe.
    (function setupCalendarSwipe() {
      const grid = document.querySelector('.cal-grid');
      if (!grid) return;
      const MIN_SWIPE_PX = 50;
      let startX = 0, startY = 0, tracking = false;

      grid.addEventListener('touchstart', e => {
        if (e.touches.length !== 1) return;
        startX = e.touches[0].clientX;
        startY = e.touches[0].clientY;
        tracking = true;
      }, { passive: true });

      grid.addEventListener('touchend', e => {
        if (!tracking) return;
        tracking = false;
        const dx = e.changedTouches[0].clientX - startX;
        const dy = e.changedTouches[0].clientY - startY;
        if (Math.abs(dx) < MIN_SWIPE_PX || Math.abs(dx) < Math.abs(dy)) return;
        changeMonth(dx < 0 ? 1 : -1);
      }, { passive: true });
    })();

    function toggleRecurrenceFields(show) {
      document.getElementById('ai-recurrence-fields').style.display = show ? 'block' : 'none';
      document.getElementById('ai-until').required = show;
    }

    function updateColorSwatch() {
      document.getElementById('ai-color-swatch').style.background = document.getElementById('ai-color').value;
    }

    function openAddItemModal() {
      document.getElementById('add-item-form').reset();
      toggleRecurrenceFields(false);
      updateColorSwatch();
      document.getElementById('add-item-error').style.display = 'none';

      const defaultDate = currentPanelDate
        || `${viewYear}-${pad(viewMonth + 1)}-${pad(new Date().getDate())}`;
      document.getElementById('ai-date').value = defaultDate;
      document.getElementById('add-item-modal').classList.add('open');
      requestAnimationFrame(() => document.getElementById('ai-title').focus());
    }

    function closeAddItemModal() {
      document.getElementById('add-item-modal').classList.remove('open');
    }

    document.getElementById('add-item-form').addEventListener('submit', async function(e) {
      e.preventDefault();
      const errorEl = document.getElementById('add-item-error');
      errorEl.style.display = 'none';

      const title = document.getElementById('ai-title').value.trim();
      const category = document.getElementById('ai-category').value;
      const due_date = document.getElementById('ai-date').value;
      const color = document.getElementById('ai-color').value;
      const recurring = document.getElementById('ai-recurring').checked;
      const frequency = recurring ? document.getElementById('ai-frequency').value : null;
      const recurrence_end = recurring ? document.getElementById('ai-until').value : null;

      if (!title || !category || !due_date) {
        errorEl.textContent = 'Title, category, and date are required.';
        errorEl.style.display = 'block';
        return;
      }
      if (recurring && !recurrence_end) {
        errorEl.textContent = 'Recurring items need an end date.';
        errorEl.style.display = 'block';
        return;
      }

      const submitBtn = document.querySelector('.ai-submit-btn');
      submitBtn.disabled = true; submitBtn.textContent = 'Adding…';
      try {
        const res = await fetch('/personal-items', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ title, category, due_date, color, frequency, recurrence_end }),
        });
        const data = await res.json();
        if (!res.ok || !data.success) {
          errorEl.textContent = data.error || 'Could not save — please try again.';
          errorEl.style.display = 'block';
          return;
        }
        deadlinesByDate = {};
        courseColors = {};
        allDeadlines = data.deadlines || [];
        allDeadlines.forEach(d => {
          if (!d.due_date) return;
          (deadlinesByDate[d.due_date] = deadlinesByDate[d.due_date] || []).push(d);
          if (!d.is_personal) colorForCourse(d.course); // personal items aren't courses — keep them out of the course legend/color cycle entirely
        });
        document.getElementById('empty-state').style.display = allDeadlines.length ? 'none' : 'block';
        renderLegend();
        renderCalendar();
        closeAddItemModal();
      } catch (err) {
        console.error('add-item submit error', err);
        errorEl.textContent = 'Network error — please try again.';
        errorEl.style.display = 'block';
      } finally {
        submitBtn.disabled = false; submitBtn.textContent = 'Add to Calendar';
      }
    });

    function goToday() {
      const now = new Date();
      viewYear = now.getFullYear(); viewMonth = now.getMonth();
      renderCalendar();
    }

    async function init() {
      const params = new URLSearchParams(window.location.search);
      const linkedDate = params.get('date');
      const now = new Date();
      if (linkedDate && /^\d{4}-\d{2}-\d{2}$/.test(linkedDate)) {
        const [y, m] = linkedDate.split('-').map(Number);
        viewYear = y; viewMonth = m - 1;
      } else {
        viewYear = now.getFullYear(); viewMonth = now.getMonth();
      }

      try {
        const res = await fetch('/calendar-data');
        const data = await res.json();
        allDeadlines = data.deadlines || [];
      } catch (e) {
        console.error('calendar-data fetch error', e);
        allDeadlines = [];
      }

      deadlinesByDate = {};
      allDeadlines.forEach(d => {
        if (!d.due_date) return;
        (deadlinesByDate[d.due_date] = deadlinesByDate[d.due_date] || []).push(d);
        if (!d.is_personal) colorForCourse(d.course); // personal items aren't courses — keep them out of the course legend/color cycle entirely
      });

      if (allDeadlines.length === 0) {
        document.getElementById('empty-state').style.display = 'block';
      }

      // The demo opens where this semester's classes begin (January for
      // spring) until that month arrives.
      if (!linkedDate && document.querySelector('.demo-bar')) {
        const first = allDeadlines.filter(d => d.due_date && !d.is_personal && !d.closed)
          .map(d => d.due_date).sort()[0];
        if (first) {
          const [y, m] = first.split('-').map(Number);
          if (y * 12 + m - 1 > viewYear * 12 + viewMonth) { viewYear = y; viewMonth = m - 1; }
        }
      }

      renderLegend();
      renderCalendar();

      if (linkedDate && /^\d{4}-\d{2}-\d{2}$/.test(linkedDate)) {
        openDayPanel(linkedDate);
      }
    }

    init();
  
