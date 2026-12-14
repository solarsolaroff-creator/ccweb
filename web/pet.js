// Питомец: пиксельные анимации Clawd (github.com/CodeChrisB/MyClawd).
// Каждый сет — enter → случайные loop → (exit), все стыкуются в одной позе.

const Pet = (() => {
  const img = document.getElementById("pet-img");
  let seq = 0;
  let back = null;
  let current = "";

  const IDLE = ["idle", "idle-coffee", "idle-doze", "idle-yawn"];
  const TOOLS = {
    bash: "bash",
    read: "reading",
    write: "writing",
    edit: "writing",
    grep: "search",
    glob: "search",
  };

  const src = (set, file) => `pet/${set}/${file}`;
  const pick = (list) => list[Math.floor(Math.random() * list.length)];
  const shuffled = (list) => list.slice().sort(() => Math.random() - 0.5);

  function begin(set) {
    const data = PET_DATA[set];
    if (!data) return;
    current = set;
    const mine = ++seq;
    img.src = src(set, "enter.gif");
    setTimeout(() => {
      if (mine !== seq) return;
      turn(set, mine, shuffled(data.loops));
    }, data.enter ?? 600);
  }

  function turn(set, mine, queue) {
    if (mine !== seq) return;
    if (!queue.length) queue = shuffled(PET_DATA[set].loops);
    const [file, ms] = queue.shift();
    img.src = src(set, file);
    setTimeout(() => turn(set, mine, queue), ms);
  }

  function play(name) {
    if (!PET_DATA[name] || name === current) return;
    clearTimeout(back);
    begin(name);
  }

  function flash(name, hold = 2200) {
    if (!PET_DATA[name]) return;
    clearTimeout(back);
    begin(name);
    back = setTimeout(() => {
      current = "";
      play(pick(IDLE));
    }, hold);
  }

  function idle() {
    play(pick(IDLE));
  }

  const forTool = (tool) => TOOLS[tool] || "thinking";

  return { play, flash, idle, forTool, pick };
})();
