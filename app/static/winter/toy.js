// Both the channel tree and the collection use the same immutable design keys.
export function paintToy(icon, design) {
  const sprite = ['red', 'blue', 'gold', 'gingerbread', 'penguin', 'amethyst'].indexOf(design);
  if (sprite >= 0) {
    icon.style.backgroundPosition = (sprite % 3 * 50) + '% ' + (sprite >= 3 ? 100 : 0) + '%';
    return;
  }
  const custom = /^custom_[0-9a-f]{32}\.(png|jpg|webp)$/.test(design);
  const src = custom ? '/static/uploads/toys/' + design : '/static/winter/star.png';
  icon.style.background = 'url(' + src + ') center / contain no-repeat';
}
