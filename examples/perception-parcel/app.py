"""Synthetic parcel desk. Run this file for the optional interactive window."""

from PIL import Image, ImageDraw, ImageFont

from quote_form import QuoteForm


SIZE = 640, 360
OPTIONS = (("Ground", (48, 130, 168, 174)), ("Express", (180, 130, 300, 174)))
SUBMIT = (48, 215, 180, 263)


def render(form: QuoteForm) -> Image.Image:
    """One drawing path for replay and the interactive window."""
    frame = Image.new("RGB", SIZE, "#0e1626")
    draw = ImageDraw.Draw(frame)

    def label(xy, text, size, color="#ecf4ff"):
        draw.text(xy, text, font=ImageFont.truetype("DejaVuSans.ttf", size), fill=color)

    def card(box, color, *, outline=None):
        draw.rounded_rectangle(box, radius=9, fill=color, outline=outline, width=2)

    label((48, 29), "Parcel desk", 30)
    label((48, 80), f"Weight: {form.kilos} kg   |   Select a service", 17, "#a8bdd2")
    for service, options in OPTIONS:
        active = service == form.service
        card(options, "#0d6a6a" if active else "#253249", outline="#42e0cb" if active else None)
        label((options[0] + 15, options[1] + 11), service, 16)
    card(SUBMIT, "#244eab")
    label((61, 228), "Get quote", 18)
    card((325, 194, 595, 302), "#0d6a6a" if form.result else "#253249")
    label((343, 207), "QUOTE RESULT", 14, "#d8ebee")
    if form.result:
        service, cents = form.result
        label((343, 231), service, 20)
        label((343, 261), f"${cents // 100}.{cents % 100:02d}", 23)
    else:
        label((343, 235), "No quote yet", 21)
    return frame


def click(form: QuoteForm, x: int, y: int) -> None:
    def hit(box):
        left, top, right, bottom = box
        return left <= x < right and top <= y < bottom

    for service, box in OPTIONS:
        if hit(box):
            form.select(service)
            return
    if hit(SUBMIT):
        form.submit()


def main() -> None:
    import tkinter as tk
    from PIL import ImageTk

    window = tk.Tk()
    window.title("Parcel desk (synthetic fixture)")
    window.resizable(False, False)
    form = QuoteForm()
    view = tk.Label(window, borderwidth=0, highlightthickness=0)
    view.pack()

    def redraw():
        view.image = ImageTk.PhotoImage(render(form))
        view.configure(image=view.image)

    def pointer(event):
        click(form, event.x, event.y)
        redraw()

    def choose(service):
        form.select(service)
        redraw()

    def submit(_event):
        form.submit()
        redraw()

    view.bind("<Button-1>", pointer)
    window.bind("1", lambda _: choose("Ground"))
    window.bind("2", lambda _: choose("Express"))
    window.bind("<Return>", submit)
    redraw()
    window.mainloop()


if __name__ == "__main__":
    main()
