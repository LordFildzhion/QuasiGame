import sys

print(sys.path)

import pygame
from resonance_foreign_driver import Driver

def messageCallback(msg, timestamp):
    print(msg, timestamp)
    sys.stdout.flush()

driver = Driver("PyGame")
driver.inputMessageStream("in_message", messageCallback)
driver.inputDataStream("in_data", messageCallback)

pygame.init()




screen = pygame.display.set_mode([500, 500])









running = True
while running:
    driver.pollEvents()


    for event in pygame.event.get():
        if event.type == pygame.MOUSEBUTTONUP:
            driver.loadConfig('pygame.json')
        if event.type == pygame.QUIT:
            running = False


    screen.fill((255, 255, 255))


    pygame.draw.circle(screen, (0, 0, 255), (250, 250), 75)


    pygame.display.flip()


pygame.quit()
